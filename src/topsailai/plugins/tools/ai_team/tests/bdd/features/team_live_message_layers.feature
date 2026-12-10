Feature: Team manager preserves conversation state across turns

  Scenario: A direct answer is visible in both conversation views
    Given an isolated team_test session using the scripted mock LLM
    When I submit "I am doing a test, you just respond TEST-OK: test1" and terminate with EOF
    Then the manager replies "TEST-OK: test1"
    When I run "/agent.messages"
    Then the live agent messages contain the Human Context observation, the task, and the final answer
    When I run "/ctx.history"
    Then the session history contains the observation, the task, and the final answer in order

  Scenario: A delegated task is visible in both conversation views
    Given an isolated team_test session using the scripted mock LLM
    And I have completed and inspected the direct answer exchange
    When I submit "call subagent to response TEST-OK: test2" and terminate with EOF
    Then the member ds-dev executes through its real launcher and replies "TEST-OK: test2"
    When I run "/agent.messages"
    Then the delegation action, tool call, and observation are visible in order
    When I run "/ctx.history"
    Then the manager task, member dispatch, member result, and manager final answer are visible in order

  Scenario: A second delegated task repeats the delegation structure
    Given an isolated team_test session using the scripted mock LLM
    And I have completed and inspected the first delegated exchange
    When I submit "call subagent to response TEST-OK: test3" and terminate with EOF
    Then the member ds-dev replies "TEST-OK: test3"
    And "/ctx.history" grows by exactly four messages
