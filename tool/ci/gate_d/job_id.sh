#!/usr/bin/env bash
# Bind the current hosted runner and job name to its numeric ID in this attempt.
set -euo pipefail
label="${1:?a workflow job name is required}"
endpoint="repos/$GITHUB_REPOSITORY/actions/runs/$GITHUB_RUN_ID/attempts/$GITHUB_RUN_ATTEMPT/jobs?per_page=100"
for interval in 0 2 5 10; do
  sleep "$interval"
  if id=$(gh api --paginate --slurp "$endpoint" |
    jq -er --arg label "$label" --arg runner "$RUNNER_NAME" --arg attempt "$GITHUB_RUN_ATTEMPT" '
      [.[].jobs[] | select(.runner_name == $runner and .status == "in_progress"
         and (.run_attempt | tostring) == $attempt
         and (.name == $label or (.name | endswith(" / " + $label)))) | .id]
      | if length == 1 then .[0] else error("expected one matching running job") end'); then
    printf 'GATE_D_JOB_ID=%s\n' "$id"
    exit 0
  fi
done
printf 'Cannot bind %s on %s at run %s attempt %s\n' "$label" "$RUNNER_NAME" "$GITHUB_RUN_ID" "$GITHUB_RUN_ATTEMPT" >&2
exit 1
