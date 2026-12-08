Feature: Stop the agent process through the control channel
  As an operator
  I want to end a running agent immediately with one control request
  So that I can reclaim a stuck or runaway session without waiting for a graceful shutdown

  Scenario: A stop request without confirmation previews the target and changes nothing
    Given a stop control server with session "bdd-stop"
    When the operator requests stop without confirmation
    Then the client receives a dry run response
    And the server process is still alive

  Scenario: A confirmed stop request ends the process after the response is delivered
    Given a stop control server with session "bdd-stop"
    When the operator requests stop with confirmation
    Then the client receives an accepted stop response
    And the server process exits without running cleanup

  Scenario: A stop request carrying an unknown payload is rejected and the process survives
    Given a stop control server with session "bdd-stop"
    When the operator requests stop with a non-empty payload
    Then the client receives an invalid payload rejection
    And the server process is still alive
    And a confirmed stop is still accepted afterwards

  Scenario: An ambiguous confirmation is rejected and the process survives
    Given a stop control server with session "bdd-stop"
    When the operator requests stop with an ambiguous confirmation
    Then the client receives an invalid payload rejection
    And the server process is still alive
    And a confirmed stop is still accepted afterwards

  Scenario: A heartbeat after a rejected stop still answers
    Given a stop control server with session "bdd-stop"
    When the operator requests stop with a non-empty payload
    And the operator requests heartbeat on the same server
    Then the client receives an invalid payload rejection
    And the heartbeat response is accepted
    And the server process is still alive

  Scenario: A dry run followed by a confirmed stop ends the process
    Given a stop control server with session "bdd-stop"
    When the operator requests stop without confirmation
    Then the client receives a dry run response
    When the operator requests stop with confirmation
    Then the client receives an accepted stop response
    And the server process exits without running cleanup
