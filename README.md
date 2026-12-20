# Batch Budget Check

An offline, provider-neutral preflight for planned API and AI batch jobs. Catch expensive batch configurations before submitting them. No credentials, provider SDKs, network requests, or runtime dependencies.

## Why use it?

One extra retry, underestimated output size, or incorrect rate unit can multiply a batch's cost. Batch Budget Check takes an explicit JSON plan, computes the initial attempt cost and the worst-case cost **under the stated assumptions**, and returns a failing exit code when the latter exceeds the budget. It works with text, image, audio, video, compute, or other metered tasks.

## Quick start

Requires Python 3.10 or newer. From the repository root:

```sh
python -m batchbudget check examples/pass.json
python -m batchbudget check examples/pass.json --json
```

The example uses fictional pricing, not any provider's rates. Install locally if you want a system command:

```sh
python -m pip install .
batch-budget-check check examples/pass.json
```

A build backend may be downloaded when installing the package. Running directly from the repository requires no installation or internet connection.

Example result:

```text
Budget: 8 USD
Reserve: 0.5 USD
Initial attempts + reserve: 3.3 USD
All allowed attempts + reserve: 6.1 USD
Remaining planned headroom: 1.9 USD
Jobs (all allowed attempts, excluding reserve):
  text-tasks: 3.2 USD
  media-tasks: 2.4 USD
Status: pass
Estimate only; no provider-side spend enforcement.
```

## Plan format

```json
{
  "version": 1,
  "currency": "USD",
  "budget": "8",
  "reserve": "0.5",
  "jobs": [
    {
      "id": "text-tasks",
      "items": 100,
      "max_attempts": 2,
      "meters": [
        {"id": "input", "quantity": 4000, "rate": "2", "rate_units": 1000000},
        {"id": "output", "quantity": 1000, "rate": "8", "rate_units": 1000000}
      ]
    }
  ]
}
```

- **budget** and optional **reserve** are exact, nonnegative decimal strings in the same currency. The reserve defaults to zero and is counted once.
- **items** is the number of tasks to run.
- **max_attempts** includes the first attempt. For example, 2 means one initial attempt and at most one retry. Specify actual limits, not the average retry count.
- Each **meter** specifies a conservative **quantity per item per attempt**, a **rate**, and the number of units covered by that rate (**rate_units**). For input tokens priced per million, set rate_units to 1000000. For fees charged per request, use quantity 1 and rate_units 1.
- Rate denominators must be powers of ten from 1 through 1 billion. Rates are nonnegative decimal strings (up to 12 whole and 9 fractional digits). No scientific notation or floating-point JSON numbers for money.
- Identifiers are 1–64 ASCII letters/digits, dots, underscores, and hyphens, starting with a letter or number. Unknown fields and duplicates are rejected to catch typos. A schema is provided in `manifest.schema.json`; the CLI additionally enforces unique IDs, duplicate JSON key rejection, and the 1 MiB file cap.

For each job:

```text
per-attempt cost = sum(quantity × rate / rate_units)
planned cost     = items × per-attempt cost
max estimate     = planned cost × max_attempts
batch total      = reserve + sum(job max estimates)
```

All calculations use exact rational arithmetic, with no binary floating point. The report keeps all significant decimal digits. A budget equal to the max estimate passes.

## Use as a CI gate

```sh
python -m batchbudget check plan.json --json
```

| Exit code | Meaning |
| --- | --- |
| 0 | Valid plan, max estimate at or under budget |
| 1 | Valid plan, max estimate above budget |
| 2 | Invalid or unreadable plan, or incorrect CLI invocation |

Use an explicit condition to stop a separate launcher from running if the gate fails. For example, in a CI step, place the check and launcher in separate sequential steps and leave the default fail-on-nonzero behavior enabled. Do not place credentials, prompt content, or production data in the plan.

## Important limitations

This is a **planning estimate, not a billing or enforcement system**. It does not call providers, verify price freshness, observe live usage, modify quotas, execute jobs, or stop a separate process. It cannot account for unexpected provider behavior, floating prices, taxes, provider minimums/rounding, currency conversion, or retries beyond the declared cap unless you model them conservatively. Use current rates, maximum credible quantities, an appropriate reserve, and independent provider-side controls. Never treat a passing result as permission to spend.

## Development

```sh
python -m unittest discover -s tests -v
```

The test suite uses synthetic plans and has no network or account dependencies.

Early-stage project. Planned work, subject to community feedback: additional unit scales, a comparison/diff command, redacted example adapters, and more cross-platform test coverage. Contributions and bug reports welcome.

## License

MIT. See [LICENSE](LICENSE).
