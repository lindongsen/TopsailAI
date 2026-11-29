Feature: A spent turn budget keeps a request failure fatal
  As an operator running an agent session
  I want a request failure to abandon the turn only while another turn can follow
  So that a single-turn run reports the failure instead of prompting for input it
  can never use, while a multi-turn conversation keeps its runtime scene

  Scenario: A single-turn interactive session keeps a provider timeout fatal
    Given a single-turn interactive session whose provider times out
    When the failing turn is executed
    Then the failure stays fatal for the turn boundary

  Scenario: A single-turn interactive session keeps an exhausted timeout fatal
    Given a single-turn interactive session whose timeout retries are exhausted
    When the failing turn is executed
    Then the failure stays fatal for the turn boundary

  Scenario: A single-turn interactive session keeps a spent request budget fatal
    Given a single-turn interactive session whose request budget is spent
    When the failing turn is executed
    Then the failure stays fatal for the turn boundary

  Scenario: A multi-turn interactive session abandons the turn on a provider timeout
    Given an unlimited-turn interactive session whose provider times out
    When the failing turn is executed
    Then the turn is abandoned and the input prompt returns

  Scenario: A single-turn interactive session still abandons a repetition verdict
    Given a single-turn interactive session whose response repeats severely
    When the failing turn is executed
    Then the turn is abandoned and the input prompt returns

  Scenario: A single-turn interactive session keeps a database write failure fatal
    Given a single-turn interactive session whose database write fails
    When the failing turn is executed
    Then the database failure stays fatal for the turn boundary

  Scenario: A multi-turn interactive session abandons the turn on a database write failure
    Given an unlimited-turn interactive session whose database write fails
    When the failing turn is executed
    Then the turn is abandoned and the input prompt returns

  Scenario: A single-turn interactive session ends the loop on a hard interrupt
    Given a single-turn interactive session whose provider is hard interrupted
    When the hard interrupted turn is executed
    Then the loop ends without prompting for another message

  Scenario: A multi-turn interactive session resumes after a hard interrupt
    Given an unlimited-turn interactive session whose provider is hard interrupted
    When the hard interrupted turn is executed
    Then the loop resumes and prompts for another message

  Scenario: A finite interactive session offers Back to chat while budget remains
    Given a finite interactive session with turn budget remaining
    When the interactive turns are executed
    Then the exhaustion menu offers Back to chat while budget remains

  Scenario: A finite interactive session omits Back to chat on the final turn
    Given a finite interactive session on its final turn
    When the interactive turns are executed
    Then the exhaustion menu omits Back to chat on the final turn
