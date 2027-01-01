# Contributing

Contributions are welcome, and they are greatly appreciated! Every little bit
helps, and credit will always be given.

## Types of Contributions

### Report Bugs

If you are reporting a bug, please include:

* Your operating system name and version.
* Any details about your local setup that might be helpful in troubleshooting.
* Detailed steps to reproduce the bug.

### Fix Bugs

Look through the GitHub issues for bugs. Anything tagged with "bug" and "help
wanted" is open to whoever wants to implement it.

### Implement Features

Look through the GitHub issues for features. Anything tagged with "enhancement"
and "help wanted" is open to whoever wants to implement it.

### Write Documentation

You can never have enough documentation! Please feel free to contribute to any
part of the documentation, such as the official docs, docstrings, or even
on the web in blog posts, articles, and such.

### Submit Feedback

If you are proposing a feature:

* Explain in detail how it would work.
* Keep the scope as narrow as possible, to make it easier to implement.
* Remember that this is a volunteer-driven project, and that contributions
  are welcome :)

## Get Started!

Ready to contribute? You need [uv](https://docs.astral.sh/uv/getting-started/installation/) and Git.

1. Download the code. The repository name is spelled `keydeamon`:

    ```console
    git clone https://github.com/MLMecham/keydeamon
    cd keydeamon
    ```

2. Install it with the development tools:

    ```console
    uv sync --extra dev
    ```

3. Run the tests to make sure everything works. They use a fake keyboard and mouse, so they won't press anything on your computer:

    ```console
    uv run pytest
    ```

4. Create a branch for your change:

    ```console
    git switch -c name-of-your-change
    ```

5. Make your change, then run the tests and the style check:

    ```console
    uv run pytest
    uv run ruff check .
    ```

6. Commit, push your branch, and open a pull request against `main`.

To preview the docs site while you edit it:

```console
uv sync --extra dev --extra docs
uv run mkdocs serve
```

## Pull Request Guidelines

1. Add tests for new behavior, and for bugs you fix.
2. If people will notice the change, update the docs and add a line to `CHANGELOG.md` under "Unreleased".
3. GitHub runs the tests on Windows and Linux with Python 3.10 and 3.14, and runs ruff. The Windows tests and ruff must pass before a pull request can be merged.

## Code of Conduct

Please note that the `keydaemon` project is released with a
[Code of Conduct](CONDUCT.md). By contributing to this project you agree to abide by its terms.
