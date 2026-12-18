@bdd @noninteractive
Feature: Observe live LLM request statistics in the workspace list
  Every listed agent process, including a task member, should expose its own
  live request rate and request-duration p95 without borrowing another agent's data.

  Scenario: JSON and table output describe the member agent's own LLM activity
    Given a workspace member agent with live LLM request statistics
    When I render the workspace list as JSON with LLM statistics
    Then the member JSON row contains its own LLM request statistics
    When I render the workspace list table with the same LLM statistics
    Then the LLM column shows requests per minute and request p95
