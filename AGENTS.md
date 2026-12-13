# Model responsibilities

- Astra handles experiment design and interpretation only.
- Sol handles coding, tests, execution, and routine monitoring. When Astra is active and a task needs any of those activities, delegate them to a Sol agent using `model: "gpt-6.2-sol"` and `fork_turns: "none"`. Give Sol the context it needs and have Sol report results and blockers. Astra should leave routine polling to Sol.
- If Sol delegation is unavailable, tell the user what work is blocked. Do not claim that the model switched.
- An explicit user instruction for the current task takes precedence over this division.
