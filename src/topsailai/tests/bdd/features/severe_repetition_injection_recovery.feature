Feature: Bounded recovery guidance for severe LLM repetition
  As an agent user
  I want a severe repetition verdict to inject one configured message and retry once
  So that a transient repetition fault can recover without looping forever

  Scenario: One severe repetition verdict injects one message and retries once
    Given a severe repetition recovery request with one repetitive response before success
    When the severe repetition recovery request is sent
    Then the first request contains no temporary recovery message
    And the retried request contains exactly one temporary recovery message
    And the successful request restores the caller-owned conversation

  Scenario: A second severe repetition verdict does not inject again
    Given a severe repetition recovery request whose repetitive responses repeat
    When the severe repetition recovery request is sent
    Then the request ends with a severe repetition error
    And the retried request contains exactly one temporary recovery message
    And the failed request restores the caller-owned conversation

  Scenario: Disabled recovery never changes the retry messages
    Given a severe repetition recovery request with recovery disabled
    When the severe repetition recovery request is sent
    Then the request ends with a severe repetition error
    And no request contains a temporary recovery message
    And the failed request restores the caller-owned conversation

  Scenario Outline: Configured recovery content is bounded and blank content falls back to continue
    Given a severe repetition recovery request configured with "<configured>"
    When the severe repetition recovery request is sent
    Then the retried request contains exactly one "<expected>" message
    And the successful request restores the caller-owned conversation

    Examples:
      | configured      | expected        |
      | please continue | please continue |
      | <empty>          | continue        |
      | <whitespace>     | continue        |
