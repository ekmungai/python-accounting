# Security policy

## Supported versions

Security fixes go into the latest release on
[PyPI](https://pypi.org/project/python-accounting/). Please upgrade to
it before reporting a problem.

## Reporting a vulnerability

Please report security problems privately, not in a public issue or
pull request. Use
[Report a vulnerability](https://github.com/ekmungai/python-accounting/security/advisories/new)
on GitHub, which only the maintainers can see.

It helps to include:

- the version of the library, the database and the Python version;
- a short script that shows the problem;
- what someone could read or change by using it.

We will confirm that the report arrived, tell you what we find, and
credit you when the fix is published, unless you would rather not be
named.

## What counts

Examples are reading or changing another Entity's records through an
accounting session, or changing posted Ledgers in a way that
`verify_ledger` does not report.

The library does not authenticate users or decide what they may do.
That is up to the application that uses it. Someone who can run any SQL
on the database can change the books; `verify_ledger` is there to help
detect it, and [issue 82](https://github.com/ekmungai/python-accounting/issues/82)
covers a known limit.
