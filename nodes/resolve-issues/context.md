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

## Choosing at the command line

A client that shows the decision form lets you change a row between `run` and `skip` before you
approve. The terminal does not: it shows the rows and asks `approve or reject? [a/r]`. A long list
is cut: the question is then `approve or reject? [a/r/m]`, and `m` shows the rest, including the
numbers that cannot run. An approval there, or one sent with
`artalized runs review <run> approve --approve`, runs every row shown as `run`, and also the rows
set to `run` that were not printed.

To run a selection, start the pipeline with the numbers of the issues to run:

```bash
artalized run github-ops:resolve-issues --input issues="12 15"
```

| Number in `issues` | What the pipeline does |
| --- | --- |
| an offered action preset to `run` | Keeps it at `run` |
| an offered action preset to `skip` by a condition in its Kind line | Keeps it at `skip`; its row says why in `skip_reason` |
| an issue that is never offered, because of its Kind line or its author | Names it and the reason in `held_back`, as without the input |
| not an open issue of the repository, or not one with the `label` | Names it in `held_back` as not run |

To run an action with a condition from the command line, remove the condition from its Kind line
once it is met and start the pipeline again. A client that shows the decision form can change the
row instead.

Every offered action whose number is not in `issues` is set to `skip`, says so in `skip_reason`
and is named in the summary as not run. Numbers are separated by spaces or commas and may start
with `#`. Any other text in `issues` stops the run at its first step, so a mistyped selection
never offers everything. When none of the named issues can run and nothing else is offered, the
run stops and says why. Without `issues`, nothing changes.

## Steps

1. `scripts/list_actions.py` lists the issues, oldest first, and writes `rows` for the decision
   form. With `issues`, it sets the rows that were not asked for to `skip` and puts the rows that
   stay at `run` first. Rejecting the form lists again.
2. `scripts/prepare_actions.py` keeps the rows set to `run` and reads each of their issues again. It
   drops one that was closed, lost its label or whose text differs from what was approved, and
   names the rows that a selection left at `skip`.
3. `scripts/report_result.py` comments the outcome on the issue and closes it when the status is
   `done` and the agent said what its check showed. Everything else stays open. It removes the
   strings it recognizes as credentials and keeps names after an `@` from notifying anyone.
4. `scripts/summarize.py` prints one line per action, those not run included, and names an action that ended with no
   recorded result.

A run that dies between an action and its report leaves the issue open. Look at what the action did
before you run it again.
