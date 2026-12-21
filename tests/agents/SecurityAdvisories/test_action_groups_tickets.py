# Copyright OpenSearch Contributors
# SPDX-License-Identifier: Apache-2.0

"""Smoke tests for ticket-related tool definitions.

Validates: Requirements 3.1, 3.2, 3.3, 3.4, 7.1
"""

import pytest

from agents.SecurityAdvisories import tool_specs


@pytest.fixture(scope="module")
def functions():
    """The SecurityAdvisories tool definitions."""
    return tool_specs.FUNCTIONS


@pytest.fixture(scope="module")
def query_tickets_func(functions):
    """Find the query_tickets function definition."""
    matches = [f for f in functions if f['name'] == 'query_tickets']
    assert len(matches) == 1, "Expected exactly one query_tickets function"
    return matches[0]


@pytest.fixture(scope="module")
def list_ticket_projects_func(functions):
    """Find the list_ticket_projects function definition."""
    matches = [f for f in functions if f['name'] == 'list_ticket_projects']
    assert len(matches) == 1, "Expected exactly one list_ticket_projects function"
    return matches[0]


class TestQueryTicketsFunction:
    """Requirement 3.1: query_tickets function exists with correct definition."""

    def test_function_exists(self, query_tickets_func):
        assert query_tickets_func['name'] == 'query_tickets'

    def test_function_has_description(self, query_tickets_func):
        desc = query_tickets_func['description']
        assert 'ticket' in desc.lower()
        assert 'CVE' in desc or 'cve' in desc.lower()

    def test_cve_id_parameter_exists(self, query_tickets_func):
        """Requirement 3.2: cve_id parameter of type string, optional."""
        params = query_tickets_func['parameters']
        assert 'cve_id' in params

    def test_cve_id_parameter_type(self, query_tickets_func):
        params = query_tickets_func['parameters']
        assert params['cve_id']['type'] == 'string'

    def test_cve_id_parameter_not_required(self, query_tickets_func):
        params = query_tickets_func['parameters']
        assert params['cve_id']['required'] is False

    def test_project_name_parameter_exists(self, query_tickets_func):
        """Requirement 3.3: project_name parameter of type string, optional."""
        params = query_tickets_func['parameters']
        assert 'project_name' in params

    def test_project_name_parameter_type(self, query_tickets_func):
        params = query_tickets_func['parameters']
        assert params['project_name']['type'] == 'string'

    def test_project_name_parameter_not_required(self, query_tickets_func):
        params = query_tickets_func['parameters']
        assert params['project_name']['required'] is False

    def test_branch_parameter_exists(self, query_tickets_func):
        """Requirement 3.4: branch parameter of type string, optional."""
        params = query_tickets_func['parameters']
        assert 'branch' in params

    def test_branch_parameter_type(self, query_tickets_func):
        params = query_tickets_func['parameters']
        assert params['branch']['type'] == 'string'

    def test_branch_parameter_not_required(self, query_tickets_func):
        params = query_tickets_func['parameters']
        assert params['branch']['required'] is False


class TestListTicketProjectsFunction:
    """Requirement 7.1: list_ticket_projects function exists with correct definition."""

    def test_function_exists(self, list_ticket_projects_func):
        assert list_ticket_projects_func['name'] == 'list_ticket_projects'

    def test_function_has_description(self, list_ticket_projects_func):
        desc = list_ticket_projects_func['description']
        assert 'project' in desc.lower()
        assert 'ticket' in desc.lower()

    def test_empty_parameters(self, list_ticket_projects_func):
        params = list_ticket_projects_func['parameters']
        assert params == {}
