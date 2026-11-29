# A52: per-test SQLite fixture cleanup

A51 traced 75 ignored database leftovers per full run to seven test modules:
test_checkpoint_conditional, test_checkpoint_crash, test_conditional_recovery,
test_ingestion_evidence_binding, test_ledger_snapshot, test_recovery_hardening
and test_recovery_reconciliation.

These instantiated another TestCase and called its setUp() directly. The chain
ultimately reached DealIngestionTests, an IsolatedAsyncioTestCase whose asyncio
runner had never been initialized. Its doCleanups() returned false after two
"asyncio runner is not initialized" assertions. The outer test ignored that
return value, hiding repository/file cleanup failures.

## Ownership contract

ledger_fixtures.py supplies ordinary synchronous LedgerFixture and
ConditionalRecoveryFixture objects. Each construction owns a fresh directory,
SQLite repository and synthetic account. Every cleanup is registered immediately
on the actual running test:

1. Register temporary directory cleanup before opening storage.
2. Register repository.close before account registration.
3. Tests register any additional connections or asynchronous task cleanup later.
4. unittest runs callbacks in reverse order: dependent connections/tasks, repository,
   then temporary directory.

Both TestCase and IsolatedAsyncioTestCase owners therefore report cleanup failures
in their own result, and continue the remaining callbacks. Partial setup, test
body errors and asynchronous cancellation retain the same cleanup boundary.
There is no child TestCase, child runner or ignored doCleanups() result.

The existing VerifiedIngestor and conditional manager construction moved into
the test helper without changing assurance, reconciliation or checkpoint rules.
All existing behavioral assertions remain intact. Production code is unchanged.

## Regression coverage

test_fixture_cleanup.py executes one real test from each affected module and
checks the working directory afterward. Before the correction it produced seven
leak failures while those inner tests reported success.

Additional regressions verify:

- An injected repository cleanup failure is reported by the owning test and
  does not skip directory cleanup.
- Failed account registration still closes the repository and removes its files.
- Test-body failure and asyncio cancellation do not leak fixtures.
- Independently constructed fixtures have separate databases and closed lifetimes.
- Actual SQLite WAL/SHM sidecars are released by dependent connection cleanup
  before the fixture directory is removed.

Run from a fresh disposable working directory with the repository src and
tests/offline directories on PYTHONPATH. The seven affected modules and cleanup
regressions can be selected with unittest; the complete offline suite remains
the normal unittest discovery command.

No existing retained database should be removed by this change. In particular,
the inventoried A50 75 files, later audit fixtures, production databases and
accepted release archive remain protected. Cleanup operates only on newly owned
temporary directories; it never scans for or deletes arbitrary *.sqlite3 files.


## A52 verification

Windows Python 3.13.18: all 75 affected tests and seven cleanup regressions passed.
The single full offline regression ran 990 tests: 988 passed, two existing
host-denied symlink skips, zero failures and zero errors. Fresh working directories
were empty after each suite; no newly leaked SQLite, WAL or SHM fixtures remained.
Default offline CLI smoke and whitespace checks passed. The original 75-file
inventory and protected databases/evidence were fingerprinted unchanged; no native
MT5 connection or production ledger/checkpoint change occurred.
