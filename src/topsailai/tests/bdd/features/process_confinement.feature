Feature: Agent process confinement
  An operator can confine an agent process so the kernel refuses writes outside
  the mounted area. An installation that has not opted in keeps running
  unconfined, and a configuration that cannot be enforced stops startup instead
  of silently running without a boundary.

  Scenario: Confinement stays off until the operator enables it
    Given confinement is not enabled
    When the entry point starts a probe that writes outside the mounted area
    Then the write succeeds
    And no confinement configuration is written

  @requires_pnut
  Scenario: An enabled confinement refuses a write outside the mounted area
    Given confinement is enabled with a configuration that mounts only the workspace
    When the entry point starts a probe that writes outside the mounted area
    Then the write is refused
    And the outside file is not created

  @requires_pnut
  Scenario: An enabled confinement permits a write inside the mounted area
    Given confinement is enabled with a configuration that mounts only the workspace
    When the entry point starts a probe that writes inside the mounted area
    Then the write succeeds

  Scenario: A missing configuration file aborts instead of running unconfined
    Given confinement is enabled and the configuration file does not exist
    When the entry point starts a probe that writes outside the mounted area
    Then startup aborts with a configuration error
    And the probe does not run

  Scenario: Literal configuration takes precedence over the configuration file
    Given confinement is enabled with both a literal configuration and a configuration file
    When the entry point resolves its configuration
    Then the literal configuration is used

  Scenario: The project configuration file is used when no override is given
    Given confinement is enabled and the project provides a configuration file
    When the entry point resolves its configuration
    Then the project configuration file is used

  @requires_pnut
  Scenario: A confined process does not start a second confinement
    Given confinement is enabled with a configuration that mounts only the workspace
    When the confined probe starts the entry point again
    Then the second entry point runs without a second confinement

  @requires_pnut
  Scenario: The caller's directory survives confinement
    Given confinement is enabled with a configuration that omits the nesting latch
    When the operator starts the entry point from another directory
    Then the caller's directory is preserved

  @requires_pnut
  Scenario: A real entry point runs inside the confinement
    Given confinement is enabled with the project configuration
    When the operator runs a real entry point
    Then the entry point prints its usage

  Scenario: A host without awk still names configurations by their content
    Given confinement is enabled and the host provides no awk
    When the entry point resolves two different configurations
    Then each configuration is named by its content
