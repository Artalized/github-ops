# resolve-issues bundle

The script steps of the `github-ops:resolve-issues` pipeline. The step that carries an action
out is an agent with its own bundle, `resolve-issue`.

## What an action looks like

An open issue in the workspace's own repository (only those with the pipeline's `label`, when one is set). Its body
says who can run it, on a line of its own:

```markdown
**Kind:** agent can run it
**Touches:** what changes, and what goes live

**Run**, on a clean, up-to-date master:

(the commands)

**Check:** how to tell that it worked
```

| Kind line | What the pipeline does |
| --- | --- |
| `agent can run it`, also with a remark in brackets | Offers it, set to `run` |
| `agent can run it` followed by a condition, such as `, once the tablet is attached` | Offers it, set to `skip` |
| anything else, such as `you run it in your terminal`, or no Kind line | Never offers it; names it and the reason in `held_back` and in the summary |

Only the issue text counts. Comments are not read, so a correction belongs in the text itself.

An issue whose author is not an owner, member or collaborator of the repository is never offered:
the label alone does not vouch for text that is about to be run.

## Steps

1. `scripts/list_actions.py` lists the issues, oldest first, and writes `rows` for the decision
   form. Rejecting the form lists again.
2. `scripts/prepare_actions.py` keeps the rows set to `run` and reads each of their issues again. It
   drops one that was closed, lost its label or whose text differs from what was approved.
3. `scripts/report_result.py` comments the outcome on the issue and closes it when the status is
   `done` and the agent said what its check showed. Everything else stays open. It removes the
   strings it recognizes as credentials and keeps names after an `@` from notifying anyone.
4. `scripts/summarize.py` prints one line per action, those not run included, and names an action that ended with no
   recorded result.

A run that dies between an action and its report leaves the issue open. Look at what the action did
before you run it again.
