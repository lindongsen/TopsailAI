Feature: Explicit ai_tool plugin loading
  The operator opts into agent lifecycle tools without changing core behaviour

  Scenario Outline: Plugin configuration and enablement control availability
    Given ai_tool plugin configuration is "<configuration>"
    When the tool registry starts in a fresh process
    Then ai_tool availability is "<availability>"

    Examples:
      | configuration | availability |
      | absent        | absent       |
      | enabled       | present      |
      | disabled      | absent       |
      | default-flag  | absent       |
