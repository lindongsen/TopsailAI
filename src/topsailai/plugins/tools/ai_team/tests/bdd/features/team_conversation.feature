Feature: Team replies and delegation preserve observable conversation state

  Scenario: A direct greeting is visible in both conversation views
    Given an isolated team_test session using the scripted mock LLM
    When I submit "hello"
    Then the manager replies "hello ok"
    When I run "/agent.messages"
    Then the live agent messages contain the greeting and reply in order
    When I run "/ctx.history"
    Then the session history contains the greeting and manager reply in order
    Then the real mock request trace has no unexpected requests

  Scenario: A second turn delegates to ds-dev
    Given an isolated team_test session using the scripted mock LLM
    And I have completed and inspected the "hello" and "hello ok" exchange
    When I submit "@ds-dev reply member ok"
    Then ds-dev executes through its real launcher and replies "member ok"
    When I run "/agent.messages"
    Then the first turn and the delegation tool exchange are visible in order
    When I run "/ctx.history"
    Then the greeting and delegation conversation are visible with correct speakers
    Then the real mock request trace has no unexpected requests
