@bdd @noninteractive
Feature: Deliver launcher context in static or dynamic mode
  The launcher assembles one context message. In static mode it passes the
  message file as the opening user observation; in dynamic mode it exposes a
  command that re-assembles the same context into the Environment system
  prompt on every refresh. Both modes must deliver identical content, so moving
  the context between message roles cannot change what the agent reads, and a
  source document edited while the session runs must reach the next refresh.

  Scenario: Dynamic script output equals the static user observation content
    Given a workspace whose launcher context is delivered in static mode
    And the same workspace whose launcher context is delivered in dynamic mode
    When the dynamic environment prompt command runs
    Then the dynamic script output equals the static user observation content

  Scenario: Dynamic script output reflects the current context sources
    Given a workspace whose launcher context is delivered in dynamic mode
    When the dynamic environment prompt command runs
    Then the dynamic script output reflects the current context sources

  Scenario: Dynamic script output equals the command stdout
    Given a workspace whose launcher context is delivered in dynamic mode
    When the dynamic environment prompt command runs
    Then the dynamic script output equals the command stdout

  Scenario: Dynamic script output is part of the environment prompt
    Given a workspace whose launcher context is delivered in dynamic mode
    When the dynamic environment prompt command runs
    Then the dynamic script output is part of the environment prompt

  Scenario: Dynamic launch leaves the opening user observation empty
    Given a workspace whose launcher context is delivered in dynamic mode
    Then the dynamic launch leaves the opening user observation empty

  Scenario: Static launch keeps the opening user observation and no script
    Given a workspace whose launcher context is delivered in static mode
    Then the static launch keeps the opening user observation and no script

  Scenario: The dynamic command carries no cached context file
    Given a workspace whose launcher context is delivered in dynamic mode
    Then the dynamic command carries no cached context file

  Scenario: A source document edited after launch reaches the next refresh
    Given a workspace whose launcher context is delivered in dynamic mode
    When the dynamic environment prompt command runs
    And a context source document is rewritten after the launch
    And the dynamic environment prompt command runs again
    Then the refreshed output reflects the rewritten document

  Scenario: The launcher context file is removed after the driver exits
    Given a workspace whose launcher context is delivered in dynamic mode
    Then the launcher context file is removed after the driver exits
