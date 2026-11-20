# Development and design

Run the regression suite from the repository root:

```sh
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
```

The tests use the standard library's `unittest`, including Streamlit application
tests. No separate test runner is required.

## Responsibility boundaries

- `capital_dynamics/config.py` owns immutable scenario settings and their
  validation. It does not import the simulation, NumPy, or Streamlit.
- `capital_dynamics/monetary.py` coordinates the annual simulation and monetary
  accounting. It re-exports `MonetaryConfig` and `validate_config` for compatibility.
- `firms.py`, `education.py`, and `energy.py` own their sector behavior; payments
  go through the simulation's ledger rather than creating independent money.
- `budget.py` owns allocation validation and calculations shared by the model
  and dashboard.
- UI modules render and collect inputs; economic calculations belong in the
  model modules so they can be tested without a running dashboard.

Prefer extending the responsible module over adding unrelated behavior to the
simulation coordinator. Avoid speculative abstractions: introduce interfaces
when there is an actual alternative implementation to support.

## Changing configuration

Add a typed field and default to `MonetaryConfig`. Validation derives boolean,
integer, string, and numeric type checks from the dataclass fields. Add bounded
fractions to `_FRACTION_FIELDS`, strictly positive settings to `_POSITIVE_FIELDS`,
and cross-field rules to `validate_config`.

Configuration construction alone does not validate a candidate. Simulation
creation and policy updates validate before applying it. Initial conditions
require a new scenario; rejected policy updates must leave the current settings,
wages, accounts, and policy log unchanged.

## Regression expectations

Preserve seeded behavior and existing import paths during structural changes.
Test invalid input as well as successful scenarios. For economic changes, verify
money, government debt, inventory, and energy accounting identities, not just
individual output values. Keep new tests deterministic and independent of
wall-clock timing.
