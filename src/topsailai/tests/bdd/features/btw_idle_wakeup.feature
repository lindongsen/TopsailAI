Feature: Wake an idle input wait when an injected message is waiting
  As an operator running an interactive agent session
  I want a "by the way" instruction written while the session sits idle to be
  acted on without me typing anything
  So that I do not have to press Enter to make the agent notice a message I
  already sent

  Scenario: A payload that arrives while the session is idle starts the next turn
    Given an interactive session with auto-continue enabled and pipe input
    And the session is idle at the input wait after the first turn
    When an injected message arrives while the session is idle
    Then the idle wait hands control back without any human input
    And the session starts a second turn without waiting for input
    And the second request carries the injected message
    And no wakeup callback outlives the wait that installed it

  Scenario: Typing suppresses the wakeup and the typed line is delivered intact
    Given an interactive session with auto-continue enabled and pipe input
    And the human is typing a line at the terminal
    When an injected message arrives while the human is typing
    Then the idle wait does not hand control back
    And the typed line is delivered as the next message
    And the second request carries both the typed line and the injected message

  Scenario: The feature is off by default so an idle payload waits for a human
    Given an interactive session with auto-continue disabled and pipe input
    And the session is idle at the input wait after the first turn
    When an injected message arrives while the session is idle
    Then the idle wait does not hand control back
    And the session waits for input after the first turn

  Scenario: A payload that arrives while the agent is working starts the next turn
    Given an interactive session with auto-continue enabled and pipe input
    When an injected message arrives while the agent is working
    Then the session starts a second turn without waiting for input
    And the second request carries the injected message
    And no idle wakeup was needed

  Scenario: A finite run does not wake for a payload that arrived during its last turn
    Given an interactive session with auto-continue enabled and a single-turn budget
    When an injected message arrives while the agent is working
    Then the session ends after the first turn
    And the payload stays pending on disk

  Scenario: A non-interactive run never installs a wakeup callback
    Given a non-interactive session with auto-continue enabled and pipe input
    And the session is idle at the input wait after the first turn
    When an injected message arrives while the session is idle
    Then the idle wait does not hand control back
    And the session waits for input after the first turn

  Scenario: Typing that stops lets the wakeup resume
    Given an interactive session with auto-continue enabled and pipe input
    And the human starts typing and then deletes the line
    When an injected message arrives while the human is typing
    Then the idle wait hands control back without any human input
    And the session starts a second turn without waiting for input
