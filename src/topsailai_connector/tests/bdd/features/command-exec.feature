Feature: The Node executes a command only where the policy grants exec
  A command line is an argv array executed directly, with no shell, so one definition
  holds on Linux, Windows and macOS. The gate is the scope's exec grant, and the Node
  is the only authority for it. A non-zero exit status is a successful execution, not a
  Node failure.

  Scenario: A granted exec runs the command and returns both streams
    Given a policy that grants exec on scope "project"
    When the node loads the policy
    Then the node starts
    When the caller runs the helper in mode "echo" on scope "project"
    Then the command succeeded
    And the command's stdout is "helper-stdout"
    And the command's stderr is "helper-stderr"
    And the command's exit status is 0

  Scenario: A non-zero exit status is a successful execution
    Given a policy that grants exec on scope "project"
    When the node loads the policy
    Then the node starts
    When the caller runs the helper in mode "exit3" on scope "project"
    Then the command succeeded
    And the command's exit status is 3

  Scenario: A scope with no exec grant refuses the command
    Given a policy that grants read on scope "project"
    When the node loads the policy
    Then the node starts
    When the caller runs the helper in mode "echo" on scope "project"
    Then the caller receives the code "denied"

  Scenario: A refused command does not disclose whether the program exists
    Given a policy that grants read on scope "project"
    When the node loads the policy
    Then the node starts
    When the caller runs the program "definitely-not-a-real-program" on scope "project"
    Then the caller receives the code "denied"

  Scenario: A program that does not exist is not found
    Given a policy that grants exec on scope "project"
    When the node loads the policy
    Then the node starts
    When the caller runs the program "definitely-not-a-real-program" on scope "project"
    Then the caller receives the code "not_found"

  Scenario: An empty argv is refused
    Given a policy that grants exec on scope "project"
    When the node loads the policy
    Then the node starts
    When the caller runs a command with no argv on scope "project"
    Then the caller receives the code "invalid_argument"

  Scenario: The child environment does not carry the tunnel token
    Given a policy that grants exec on scope "project"
    And the node environment holds a tunnel token
    When the node loads the policy
    Then the node starts
    When the caller runs the helper in mode "env" on scope "project"
    Then the command succeeded
    And the command's stdout is ""
