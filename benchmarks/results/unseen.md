| Agent | Hidden mistake | Right answer | Fathom gave it |
|---|---|---|---|
| Email assistant | Reads the wrong day | `read_mail` | 100 of 100 |
| Coding agent | Edits the wrong file | `choose_file` | 100 of 100 |
| Research agent | Makes up a number | `final_answer` | 100 of 100 |
| Agent with a bad prompt | Told to do the wrong thing | no single step | 100 of 100 |
| Agent with a bug in its code | Fails every time | no single step | 100 of 100 |

What it said the first time:

- **Email assistant:** Doing 'read_mail' (steps[0]) again, the run failed 1 of 5 times. Keeping it and redoing only what follows, it failed 5 of 5 times. So this step decided the failure.
- **Coding agent:** Doing 'choose_file' (steps[2]) again, the run failed 2 of 6 times. Keeping it and redoing only what follows, it failed 6 of 6 times. So this step decided the failure. Even so, redoing it still failed 33% of the time, so an earlier step may matter too. To look for one, pass steps=range(0, 2). share_blame shows how much each step contributed.
- **Research agent:** Doing 'final_answer' (steps[4]) again, the run failed 0 of 4 times. Keeping it and redoing only what follows, it failed 4 of 4 times. So this step decided the failure.
- **Agent with a bad prompt:** The run always failed again (7 of 7 replays), whichever step it restarted from. The agent repeats this mistake, so look at its prompt, model or tools rather than at one step.
- **Agent with a bug in its code:** The run always failed again (7 of 7 replays), whichever step it restarted from. The agent repeats this mistake, so look at its prompt, model or tools rather than at one step.
