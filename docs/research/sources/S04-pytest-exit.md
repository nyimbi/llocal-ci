# Extract: S04-pytest-exit

Quoted verbatim from the stored markdown of this source.

> Running pytest can result in seven different exit codes: Exit code 0: All tests were collected and passed successfully Exit code 1: Tests were collected and run but some of the tests failed Exit code 2: Test execution was interrupted by the user Exit code 3: Internal error happened while executing tests, or a plugin raised while importing Exit code 4: pytest command line usage error, including a p

- locator: markdown, whitespace-normalised text starting at character 1707 (line 1)

> They are represented by the pytest.ExitCode enum. The exit codes being a part of the public API can be imported and accessed directly using: from pytest import ExitCode Note If you would like to customize the exit code in some scenarios, specifically when no tests are collected, consider using the pytest-custom_exit_code plugin.

- locator: markdown, whitespace-normalised text starting at character 2279 (line 1)
