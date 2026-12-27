Feature: Observe the final LLM provider request boundary
  The core exposes a report-only checkpoint after request preparation and immediately before provider send.

  Scenario: A configured Module runs immediately before provider send
    Given a configured final LLM request observer
    When the final provider request boundary is crossed
    Then the observer runs before the provider with no request payload
    And the provider receives the unchanged request parameters

  Scenario: An ordinary observer failure does not suppress provider send
    Given a failing final LLM request observer
    When the final provider request boundary is crossed
    Then the provider still receives the unchanged request parameters
