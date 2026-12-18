@bdd @noninteractive
Feature: Observe live Agent statistics in the workspace list
  Every listed Agent process, including a task member, should expose its own
  live token, tool, LLM-request, and settled-turn statistics without borrowing
  another Agent's data or publishing the LLM snapshot twice.

  Scenario: An active member exposes one complete live statistics projection
    Given a workspace member agent with live LLM request statistics
    When I render the workspace list as JSON with LLM statistics
    Then the member JSON row contains its complete nonduplicated live statistics
    When I render the workspace list table with the same LLM statistics
    Then the LLM column shows requests per minute and request p95
