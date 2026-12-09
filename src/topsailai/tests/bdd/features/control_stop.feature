Feature: Stop the agent process through the control channel
  As an operator
  I want to end a running agent immediately with one control request
  So that I can reclaim a stuck or runaway session without waiting for a graceful shutdown

  Scenario: A stop request with an empty payload ends the process after the response is delivered
    Given a stop control server with session "bdd-stop"
    When the operator requests stop
    Then the client receives an accepted stop response
    And the server process exits without running cleanup

  Scenario: A stop request carrying an unknown payload key is rejected and the process survives
    Given a stop control server with session "bdd-stop"
    When the operator requests stop with a non-empty payload
    Then the client receives an invalid payload rejection
    And the server process is still alive
    When the operator requests stop
    Then the client receives an accepted stop response
    And the server process exits without running cleanup

  Scenario: The retired confirm key is rejected and the process survives
    Given a stop control server with session "bdd-stop"
    When the operator requests stop with the retired confirm key
    Then the client receives an invalid payload rejection
    And the server process is still alive
    When the operator requests stop
    Then the client receives an accepted stop response
    And the server process exits without running cleanup

  Scenario: A heartbeat after a rejected stop still answers
    Given a stop control server with session "bdd-stop"
    When the operator requests stop with a non-empty payload
    And the operator requests heartbeat on the same server
    Then the client receives an invalid payload rejection
    And the heartbeat response is accepted
    And the server process is still alive
