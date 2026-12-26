# Contributing to Fathom

Fathom is maintained by one person. Bug reports, ideas and pull requests are welcome.

## Report a bug

Open an issue with:

- what you did, what you expected and what happened,
- the smallest agent that shows it, if you can,
- your Python version and operating system.

Remove API keys and private data first. Saved recordings hold real prompts and outputs.

## Set up

You need Python 3.10 or newer, Node.js 24 and Docker.

```bash
git clone https://github.com/abhishektiwari8626-ctrl/Fathom.git
cd Fathom
pip install -e ".[dev]"
pip install -r backend/requirements.txt
npm ci --prefix frontend
docker compose up --build --wait
docker compose exec postgres createdb -U fathom fathom_test   # once, for the server's tests
```

## Run the tests

```bash
pytest                                                        # library, agents, benchmarks
cd backend && pytest                                          # server; it empties the database fathom_test
npm test --prefix frontend && npm run build --prefix frontend # web UI, from the main folder
```

GitHub runs the same tests on Linux and Windows for every push to `main` and every pull request.

## Send a change

1. Fork the repository and create a branch, for example `fix/replay-timeout`.
2. For a bug, first add a test that fails because of it. For a new feature, add tests that show what it does.
3. Keep the change small and about one thing. Update the README or [ARCHITECTURE.md](ARCHITECTURE.md) if they are no longer true.
4. Start the commit message with its kind: `[feat]`, `[fix]`, `[docs]` or `[test]`, then say what changed.
5. Open a pull request against `main` and say how you tested it.

Three rules matter most in this project:

- **Never commit secrets.** Keys belong in `.env`, which git ignores.
- **A replay must never repeat a write**, such as a payment or a sent message.
- **Report results as they are.** Numbers in the README come from the scripts in `benchmarks/`, also when they look bad.

By contributing you agree that your work is published under the [MIT licence](LICENSE).
