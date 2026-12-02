# Execution and validation

1. Create and publish this approved task record in the existing rollout worktree.
2. Integrate each owned change as a separate Conventional Commit. Inspect status
   and stage explicit paths only. Push each completed commit.
3. Open one rollout PR, review the combined diff and run hosted validation.
4. Read failed jobs through `gh`, correct source and repeat affected CI checks.
5. Record exact tested PR revision, run/job conclusions, artifact metadata and
   hosted `assembleApp` log evidence. Build results do not imply device execution.
6. Merge only after all PR workflows succeed, then confirm final main workflows.
7. Update durable acceptance records, detach and recycle the worktree, remove
   branch refs and inspect open PRs. Preserve user-owned original checkout files.

## Publication review notes

See `research/template-publication.md` for provenance and ignored catalog scope.
The workspace plan and the user's latest scope correction govern the diff.
No cross-app changes may enter this PR before the separately required freeze.
