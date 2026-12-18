# Copyright OpenSearch Contributors
# Copyright (c) 2026 Atlassian US, Inc.
# SPDX-License-Identifier: Apache-2.0

"""Exercise the metrics Lambda with only the OpenSearch transport and config stubbed."""

import json
import sys
from pathlib import Path
from unittest.mock import Mock, patch

import pytest


@pytest.fixture
def metrics(monkeypatch):
    path = Path(__file__).resolve().parents[3] / 'agents' / 'metrics' / 'lambda'
    monkeypatch.syspath_prepend(str(path))
    aws = Mock()
    with patch.dict(sys.modules, {'aws_utils': aws, 'config': Mock(config=Mock(bedrock_message_version='1.0'))}):
        # Each agent packages its own lambda_function and helpers under the same module names.
        for module in path.glob('*.py'):
            if module.stem not in ('config', 'aws_utils', '__init__'):
                sys.modules.pop(module.stem, None)
        from lambda_function import lambda_handler

        def invoke(function='get_integration_test_failures', **params):
            event = {'actionGroup': 'metricsActionGroup', 'function': function,
                     'parameters': [{'name': k, 'value': v} for k, v in params.items()]}
            response = lambda_handler(event, None)['response']['functionResponse']
            return json.loads(response['responseBody']['TEXT']['body'])

        yield invoke, aws.opensearch_request


BUILD = {'version': '2.19.9', 'distribution_build_number': '12394'}


def bucket(component, status, arch='x64'):
    key = {'component': component, 'platform': 'linux', 'architecture': arch, 'distribution': 'tar'}
    source = {'component_build_result': status, 'integ_test_build_number': 10}
    return {'key': key, 'latest': {'hits': {'hits': [{'_source': source}]}}}


def page(*buckets, **kwargs):
    return {'aggregations': {'configurations': {'buckets': list(buckets), **kwargs}}}


def test_selects_latest_before_counting_failures(metrics):
    invoke, search = metrics
    search.return_value = page(bucket('alerting', 'passed'), bucket('alerting', 'failed', 'arm64'))

    result = invoke(**BUILD)

    method, path, body = search.call_args.args
    assert (method, path) == ('GET', '/opensearch-integration-test-results-*/_search')
    # No status filter: a passing rerun must be eligible for the top hit.
    assert body['query'] == {'bool': {'filter': [
        {'term': {'version': '2.19.9'}}, {'term': {'distribution_build_number': 12394}},
    ]}}
    groups = body['aggs']['configurations']
    assert [next(iter(s)) for s in groups['composite']['sources']] == [
        'component', 'platform', 'architecture', 'distribution',
    ]
    top = groups['aggs']['latest']['top_hits']
    assert top['size'] == 1
    assert top['sort'] == [{'integ_test_build_number': 'desc'}]
    assert result['total_configurations'] == 2
    assert result['failed_configurations'] == 1
    assert [row['architecture'] for row in result['failures']] == ['arm64']


def test_counts_all_pages_even_when_details_are_truncated(metrics):
    invoke, search = metrics
    cursor = {'component': 'z', 'platform': 'linux', 'architecture': 'x64', 'distribution': 'tar'}
    search.side_effect = [
        page(bucket('a', 'passed'), after_key=cursor),
        page(*(bucket(f'z{n}', 'failed') for n in range(26))),
    ]

    result = invoke(**BUILD)

    assert search.call_args.args[2]['aggs']['configurations']['composite']['after'] == cursor
    assert result['failed_configurations'] == 26
    assert result['truncated'] is True
    assert len(result['failures']) == 25


def test_non_advancing_cursor_does_not_return_a_partial_count(metrics):
    invoke, search = metrics
    repeated = page(bucket('alerting', 'failed'), after_key={'component': 'alerting'})
    search.side_effect = [repeated, repeated]
    assert 'unknown' in invoke(**BUILD)['error']
    assert search.call_count == 2


def test_missing_results_are_distinct_from_all_passing(metrics):
    invoke, search = metrics
    search.side_effect = [page(), page(bucket('alerting', 'passed'))]
    missing = invoke(**BUILD)
    assert missing['found'] is False
    assert 'failed_configurations' not in missing
    assert invoke(**BUILD)['failed_configurations'] == 0


@pytest.mark.parametrize('response', [
    {'timed_out': True}, {'_shards': {'failed': 1}}, page(bucket('alerting', 'unknown')),
    {'hits': {'hits': []}}, page({'key': {'component': 'alerting'}, 'latest': {'hits': {'hits': []}}}),
])
def test_incomplete_results_never_indicate_success(metrics, response):
    invoke, search = metrics
    search.return_value = response
    result = invoke(**BUILD)
    assert 'unknown' in result['error']
    assert 'failed_configurations' not in result


@pytest.mark.parametrize('params', [{'version': '2.19.9'}, {'distribution_build_number': '12394'},
                                    {'version': '2.19.9', 'distribution_build_number': 'RC1'}])
def test_invalid_scope_does_not_query(metrics, params):
    invoke, search = metrics
    assert 'error' in invoke(**params)
    search.assert_not_called()


def test_case_failures_cannot_be_reported_as_current_component_results(metrics):
    invoke, search = metrics
    search.return_value = {'hits': {'hits': [{
        '_index': 'opensearch-integration-test-failures-12-2026',
        '_source': {'component': 'alerting', 'test_type': 'with-security', 'test_name': 'old_failure'},
    }]}}
    result = invoke('query_metrics', version='2.19.9', query='list integration test failures for build 12394')
    assert 'get_integration_test_failures' in result['error']
    assert 'results' not in result
