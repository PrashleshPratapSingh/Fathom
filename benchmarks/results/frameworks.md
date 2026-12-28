| Agent | Built with | Hidden mistake | Right answer | Fathom gave it |
|---|---|---|---|---|
| Travel agent | `create_agent` | Buys the wrong ticket | step 4 | 100 of 100 |
| Report writer | a LangGraph graph | Drops a part | step 4 | 100 of 100 |
| Question answerer | a chain with a retriever | Looks up the wrong thing | step 1 | 100 of 100 |
| Agent with a bad prompt | `create_agent` | Told to do the wrong thing | no single step | 100 of 100 |

What it said the first time (`steps[0]` is step 1):

- **Travel agent:** Doing 'model' (steps[3]) again, the run failed 2 of 6 times. Keeping it and redoing only what follows, it failed 6 of 6 times. So this step decided the failure. Even so, redoing it still failed 33% of the time, so an earlier step may matter too. To look for one, pass steps=range(0, 3). share_blame shows how much each step contributed.
- **Report writer:** Doing 'edit' (steps[3]) again, the run failed 1 of 5 times. Keeping it and redoing only what follows, it failed 5 of 5 times. So this step decided the failure.
- **Question answerer:** Doing 'rewrite' (steps[0]) again, the run failed 1 of 5 times. Keeping it and redoing only what follows, it failed 5 of 5 times. So this step decided the failure.
- **Agent with a bad prompt:** The run always failed again (8 of 8 replays), whichever step it restarted from. The agent repeats this mistake, so look at its prompt, model or tools rather than at one step.
