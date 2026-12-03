# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0
"""Tests for Config and _ConfigProxy.

These tests need the REAL config module, so we reload it from source
to bypass the mock in conftest.py.
"""

import importlib
import json
import os
from unittest.mock import patch

import boto3
import pytest
from moto import mock_aws

# Path to the real config module
_CONFIG_PATH = os.path.join(os.path.dirname(__file__), '..', '..', '..', 'lambda', 'oscar-agent')


def _load_real_config_module():
    """Import the real config module from oscar-agent, bypassing the conftest mock."""
    spec = importlib.util.spec_from_file_location(
        'real_config', os.path.join(_CONFIG_PATH, 'config.py'),
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _setup_aws(slack_token='xoxb-test', signing_secret='secret123',
               users='U1,U2', channels='C1,C2'):
    """Create central secret and SSM params in moto."""
    sm = boto3.client('secretsmanager', region_name='us-east-1')
    sm.create_secret(
        Name='oscar-central-env-test',
        SecretString=json.dumps({
            'SLACK_BOT_TOKEN': slack_token,
            'SLACK_SIGNING_SECRET': signing_secret,
            'FULLY_AUTHORIZED_USERS': users,
            'CHANNEL_ALLOW_LIST': channels,
        }),
    )
    ssm = boto3.client('ssm', region_name='us-east-1')
    ssm.put_parameter(Name='/oscar/test/agentcore/runtime-arn', Value=RUNTIME_ARN, Type='String')


RUNTIME_ARN = 'arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/oscar_test-abc123'

BASE_ENV = {
    'AWS_REGION': 'us-east-1',
    'CENTRAL_SECRET_NAME': 'oscar-central-env-test',
    'CONTEXT_TABLE_NAME': 'test-context',
    'OSCAR_AGENTCORE_RUNTIME_ARN_PARAM_PATH': '/oscar/test/agentcore/runtime-arn',
}


class TestConfig:

    @mock_aws
    def test_loads_slack_tokens_from_central_secret(self):
        _setup_aws()
        with patch.dict(os.environ, BASE_ENV, clear=False):
            mod = _load_real_config_module()
            cfg = mod.Config(validate_required=False)
            assert cfg.slack_bot_token == 'xoxb-test'
            assert cfg.slack_signing_secret == 'secret123'

    @mock_aws
    def test_parses_comma_separated_user_lists(self):
        _setup_aws()
        with patch.dict(os.environ, BASE_ENV, clear=False):
            mod = _load_real_config_module()
            cfg = mod.Config(validate_required=False)
            assert cfg.fully_authorized_users == ['U1', 'U2']

    @mock_aws
    def test_parses_channel_allow_list(self):
        _setup_aws()
        with patch.dict(os.environ, BASE_ENV, clear=False):
            mod = _load_real_config_module()
            cfg = mod.Config(validate_required=False)
            assert cfg.channel_allow_list == ['C1', 'C2']

    @mock_aws
    def test_loads_runtime_arn_from_ssm(self):
        _setup_aws()
        with patch.dict(os.environ, BASE_ENV, clear=False):
            mod = _load_real_config_module()
            cfg = mod.Config(validate_required=False)
            assert cfg.oscar_agentcore_runtime_arn == RUNTIME_ARN

    @mock_aws
    def test_missing_runtime_arn_does_not_break_startup(self):
        """During a cutover deploy the runtime doesn't exist yet; the bot must still start."""
        _setup_aws()
        boto3.client('ssm', region_name='us-east-1').delete_parameter(Name='/oscar/test/agentcore/runtime-arn')
        with patch.dict(os.environ, BASE_ENV, clear=False):
            mod = _load_real_config_module()
            cfg = mod.Config(validate_required=True)
            assert cfg.oscar_agentcore_runtime_arn is None

    def test_missing_central_secret_name_returns_empty_tokens(self):
        env = {k: v for k, v in BASE_ENV.items() if k != 'CENTRAL_SECRET_NAME'}
        with patch.dict(os.environ, env, clear=False):
            mod = _load_real_config_module()
            cfg = mod.Config(validate_required=False)
            assert cfg.slack_bot_token == ''

    @mock_aws
    def test_validation_raises_on_missing_slack_token(self):
        _setup_aws(slack_token='')
        with patch.dict(os.environ, BASE_ENV, clear=False):
            mod = _load_real_config_module()
            with pytest.raises(ValueError, match='SLACK_BOT_TOKEN'):
                mod.Config(validate_required=True)

    def test_context_ttl_default_604800(self):
        with patch.dict(os.environ, BASE_ENV, clear=False):
            mod = _load_real_config_module()
            cfg = mod.Config(validate_required=False)
            assert cfg.context_ttl == 604800

    def test_context_ttl_from_env(self):
        with patch.dict(os.environ, {**BASE_ENV, 'CONTEXT_TTL': '3600'}, clear=False):
            mod = _load_real_config_module()
            cfg = mod.Config(validate_required=False)
            assert cfg.context_ttl == 3600

    def test_enable_dm_default_false(self):
        with patch.dict(os.environ, BASE_ENV, clear=False):
            mod = _load_real_config_module()
            cfg = mod.Config(validate_required=False)
            assert cfg.enable_dm is False

    def test_enable_dm_true_from_env(self):
        with patch.dict(os.environ, {**BASE_ENV, 'ENABLE_DM': 'true'}, clear=False):
            mod = _load_real_config_module()
            cfg = mod.Config(validate_required=False)
            assert cfg.enable_dm is True

    def test_enable_2pr_default_false(self):
        env = {**BASE_ENV}
        env.pop('ENABLE_2PR', None)
        with patch.dict(os.environ, env, clear=True):
            mod = _load_real_config_module()
            cfg = mod.Config(validate_required=False)
            assert cfg.enable_2pr is False

    def test_enable_2pr_true_from_env(self):
        with patch.dict(os.environ, {**BASE_ENV, 'ENABLE_2PR': 'true'}, clear=False):
            mod = _load_real_config_module()
            cfg = mod.Config(validate_required=False)
            assert cfg.enable_2pr is True

    def test_agent_timeout_default_90(self):
        with patch.dict(os.environ, BASE_ENV, clear=False):
            mod = _load_real_config_module()
            cfg = mod.Config(validate_required=False)
            assert cfg.agent_timeout == 90

    def test_regex_patterns_populated(self):
        with patch.dict(os.environ, BASE_ENV, clear=False):
            mod = _load_real_config_module()
            cfg = mod.Config(validate_required=False)
            for key, value in cfg.patterns.items():
                assert value, f"Pattern '{key}' is empty"


class TestConfigProxy:

    def test_proxy_tracks_request_id(self):
        mod = _load_real_config_module()
        proxy = mod._ConfigProxy()
        proxy.set_request_id('req-123')
        assert proxy.aws_request_id == 'req-123'

    def test_proxy_starts_uncached(self):
        mod = _load_real_config_module()
        proxy = mod._ConfigProxy()
        assert proxy._cached_config is None
