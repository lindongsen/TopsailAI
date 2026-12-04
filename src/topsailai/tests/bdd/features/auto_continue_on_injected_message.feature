Feature: Continue the turn loop when an injected message is waiting
  As an operator running an interactive agent session
  I want a pending injected message to start the next turn on its own
  So that a "by the way" instruction written while the agent was busy is acted
  on immediately instead of waiting for me to type something

  Scenario: A pending injected message continues the session without a prompt
    Given an interactive session with auto-continue enabled
    And an injected message arrives while the first turn is running
    When the first turn finishes
    Then the session starts a second turn without waiting for input
    And the second request carries the injected message
    And the second request does not replay the first request

  Scenario: The feature is off by default
    Given an interactive session with auto-continue disabled
    And an injected message arrives while the first turn is running
    When the first turn finishes
    Then the session waits for input after the first turn
    And only one request reaches the provider

  Scenario: A spent turn budget wins over a pending injected message
    Given an interactive single-turn session with auto-continue enabled
    And an injected message arrives while the first turn is running
    When the first turn finishes
    Then the session ends without waiting for input
    And only one request reaches the provider

  Scenario: An empty inject file does not start a turn that injects nothing
    Given an interactive session with auto-continue enabled
    And no injected message arrives
    When the first turn finishes
    Then the session waits for input after the first turn
    And only one request reaches the provider
