Feature: Retain the last user message across a context summary
  As an agent operator
  I want to decide whether the most recent human message survives a context summary
  So that an already-finished task is not re-read as a new one on the next turn


  # ------------------------------------------------------------------
  # Group A: the built-in default.
  #
  # The variable is left unset here. Setting it to the same value would pass
  # even if the default were wrong, so only an unset run proves the default.
  # ------------------------------------------------------------------

  Scenario: The default keeps the last user message in the persisted session
    Given the last user message retention switch is unset
    And a seeded conversation with an opening observation and a human task
    When the user-facing summarization completes
    Then the last user message is kept in memory
    And the last user message is kept in storage
    And the summary is kept in memory
    And the summary request reached the provider exactly once

  Scenario: The default keeps the last user message in the in-memory session
    Given the last user message retention switch is unset
    And a seeded conversation with an opening observation and a human task
    When the user-facing summarization completes without a session
    Then the last user message is kept in memory
    And the summary is kept in memory
    And the summary request reached the provider exactly once

  Scenario: The default keeps the last user message in the agent layer
    Given the last user message retention switch is unset
    And a seeded conversation with an opening observation and a human task
    When the agent-layer summarization completes
    Then the last user message is kept in agent memory
    And the summary request reached the provider exactly once

  # ------------------------------------------------------------------
  # Group B: the switch explicitly enabled.
  # ------------------------------------------------------------------

  Scenario: An enabled switch keeps the last user message in the persisted session
    Given the last user message retention switch is 1
    And a seeded conversation with an opening observation and a human task
    When the user-facing summarization completes
    Then the last user message is kept in memory
    And the last user message is kept in storage
    And the summary request reached the provider exactly once

  Scenario: An enabled switch keeps the last user message in the in-memory session
    Given the last user message retention switch is 1
    And a seeded conversation with an opening observation and a human task
    When the user-facing summarization completes without a session
    Then the last user message is kept in memory
    And the summary request reached the provider exactly once

  Scenario: An enabled switch keeps the last user message in the agent layer
    Given the last user message retention switch is 1
    And a seeded conversation with an opening observation and a human task
    When the agent-layer summarization completes
    Then the last user message is kept in agent memory
    And the summary request reached the provider exactly once

  # ------------------------------------------------------------------
  # Group C: the switch disabled. This is the behaviour the human asked for:
  # the already-done task must not be re-read as a new one.
  # ------------------------------------------------------------------

  Scenario: A disabled switch drops the last user message from the persisted session
    Given the last user message retention switch is 0
    And a seeded conversation with an opening observation and a human task
    When the user-facing summarization completes
    Then the last user message is dropped from memory
    And the last user message is deleted from storage
    And the summary is kept in memory
    And the summary request reached the provider exactly once

  Scenario: A disabled switch drops the last user message from the in-memory session
    Given the last user message retention switch is 0
    And a seeded conversation with an opening observation and a human task
    When the user-facing summarization completes without a session
    Then the last user message is dropped from memory
    And the summary is kept in memory
    And the summary request reached the provider exactly once

  Scenario: A disabled switch drops the last user message from the agent layer
    Given the last user message retention switch is 0
    And a seeded conversation with an opening observation and a human task
    When the agent-layer summarization completes
    Then the last user message is dropped from agent memory
    And the summary request reached the provider exactly once

  Scenario: A disabled switch still keeps the intrinsic head
    Given the last user message retention switch is 0
    And a seeded conversation with an opening observation and a human task
    When the user-facing summarization completes
    Then the opening observation is kept in memory
    And the last user message is dropped from memory

  # ------------------------------------------------------------------
  # Group D: the partitions. The feasibility half and the reconstruction half
  # read the same switch, so they must agree about which messages the summary
  # is allowed to consume.
  # ------------------------------------------------------------------

  Scenario: The default partitions preserve the last user message
    Given the last user message retention switch is unset
    And a seeded conversation with an opening observation and a human task
    When the summary partitions are built
    Then the User2Agent partitions preserve the last user message
    And the Agent2LLM partitions preserve the last user message

  Scenario: An enabled switch partitions preserve the last user message
    Given the last user message retention switch is 1
    And a seeded conversation with an opening observation and a human task
    When the summary partitions are built
    Then the User2Agent partitions preserve the last user message
    And the Agent2LLM partitions preserve the last user message

  Scenario: A disabled switch partitions compress the last user message
    Given the last user message retention switch is 0
    And a seeded conversation with an opening observation and a human task
    When the summary partitions are built
    Then the User2Agent partitions compress the last user message
    And the Agent2LLM partitions compress the last user message

  # ------------------------------------------------------------------
  # Group E: the summary itself is unaffected by the switch.
  # ------------------------------------------------------------------

  Scenario: A disabled switch still produces exactly one summary message
    Given the last user message retention switch is 0
    And a seeded conversation with an opening observation and a human task
    When the user-facing summarization completes
    Then the summary answer is the only assistant message added
    And the summary is kept in storage