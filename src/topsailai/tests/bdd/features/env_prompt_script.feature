Feature: Command-produced environment prompt fragment
  As an agent operator
  I want a command whose output becomes part of the environment prompt
  So that computed environment facts reach the model without a stored file

  Scenario: Command output reaches the model in the environment message
    Given an environment prompt script scenario with a private mock LLM server
    When the agent sends one real LLM request with the environment message refreshed
    Then the environment prompt mock server received exactly 1 completion request
    And the captured request contains the script fragment in a system message
    And the captured request contains no script fragment in a user message

  Scenario: Changed command output reaches the model at the next refresh
    Given an environment prompt script scenario with a private mock LLM server
    When the agent sends one real LLM request with the environment message refreshed
    And the script source is rewritten to a new fragment
    And the agent sends a second real LLM request on the same chat
    Then the environment prompt mock server received exactly 2 completion requests
    And the second captured request contains the new script fragment
    And the second captured request omits the previous script fragment
