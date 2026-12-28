@bdd @noninteractive
Feature: Deliver launcher context in static or dynamic mode
  The launcher assembles one context message. In static mode it passes the
  message file as the opening user observation; in dynamic mode it keeps the
  same bytes in a launcher-owned cache and exposes a command that reads that
  cache into the Environment system prompt. Both modes must deliver identical
  content, so moving the context between message roles cannot change what the
  agent reads.

  Scenario: Dynamic script output equals the static user observation content
    Given a workspace whose launcher context is delivered in static mode
    And the same workspace whose launcher context is delivered in dynamic mode
    When the dynamic environment prompt command runs
    Then the dynamic script output equals the static user observation content

  Scenario: Dynamic script output equals the cached context file content
    Given a workspace whose launcher context is delivered in dynamic mode
    When the dynamic environment prompt command runs
    Then the dynamic script output equals the cached context file content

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

  Scenario: The dynamic command names the cached context file
    Given a workspace whose launcher context is delivered in dynamic mode
    Then the dynamic command names the cached context file

  Scenario: The dynamic cache file is removed after the driver exits
    Given a workspace whose launcher context is delivered in dynamic mode
    Then the dynamic cache file is removed after the driver exits
