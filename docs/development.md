# Development and design

Use Python 3.11 or newer (required by Streamlit). Run the development checks
from the repository root:

```sh
python -m pip install -r requirements-dev.txt
python -m ruff check .
python -m mypy
python -m unittest discover -s tests -v
```

The tests use the standard library's `unittest`, including Streamlit application
tests. No separate test runner is required.
Ruff checks syntax errors, unused imports, and common correctness traps without
requiring a repository-wide formatting rewrite. Its version is pinned in
`requirements-dev.txt`; runtime dependencies remain separate in `requirements.txt`.
GitHub Actions runs these same commands on Linux (Python 3.11 and 3.12) and
Windows (Python 3.12).

## Responsibility boundaries

- `capital_dynamics/config.py` owns immutable scenario settings and their
  validation. It does not import the simulation, NumPy, or Streamlit.
- `capital_dynamics/monetary.py` coordinates the annual simulation and monetary
  accounting. It re-exports `MonetaryConfig` and `validate_config` for compatibility.
- `firms.py`, `education.py`, and `energy.py` own their sector behavior; payments
  go through the simulation's ledger rather than creating independent money.
- `budget.py` owns allocation validation and calculations shared by the model
  and dashboard.
- `fiscal.py` owns wealth tax collection, budget preparation after mandatory
  debt service, UBI/pension/provider payments, and public investment execution.
  The coordinator retains delegating entry points and annual ordering.
- `residents.py` owns the shared resident record, re-exported as
  `monetary.Resident`. `demography.py` owns initial cohort creation, mortality
  observations, estate settlement, aging, and births, with delegating simulation
  entry points.
- `healthcare.py` owns public mortality protection, private premium quotes,
  coverage selection, and provider-income recycling. Public healthcare
  appropriations remain fiscal policy; mortality draws remain demographics.
- `ledger.py` owns deposit transfers, creation/destruction, and the bounded
  transaction journal. It has no simulation or policy dependency. The simulation
  books the matching reserves, debt, equity, and annual flows.
- `reconciliation.py` owns annual financial identities and bank realized-profit
  diagnostics. It accepts immutable opening/closing stocks and read-only flow
  and spending mappings, returning a detached result. The coordinator collects
  observations after demographics and publishes diagnostics before recording
  the completed year; reconciliation neither repairs balances nor moves money.
- `credit.py` owns pure household risk scoring and underwriting. It accepts an
  immutable borrower observation and configuration, not the mutable simulation.
- `household_credit.py` owns borrower observation collection, household contract
  creation, repayment servicing, collateral liquidation, and residual write-offs.
  It calls pure underwriting and the shared bank-capacity boundary. The
  simulation re-exports `Loan` and retains delegating credit entry points.
- `business_credit.py` owns the business loan contract, working-capital
  origination, servicing, and residual debt resolution. `FirmLoan` remains
  available from `firms` and `monetary` for compatibility.
- `banking.py` owns bank book/prudential valuation, combined loan exposure,
  observation collection, and dividend execution. `bank_policy.py` owns pure
  capital/reserve/cap lending and dividend limits over immutable `BankPosition`
  and `BankLimits` inputs. The coordinator retains compatible bank query methods
  and properties.
- `households.py` owns household investment demand, pro-rata goods/credit
  allocation, investment-risk capital formation, and consumption. The
  coordinator retains public-before-private investment phase ordering.
- `technology.py` owns frontier growth/discovery policy and schedules firm
  innovation/adoption through the market. The coordinator retains the independent
  seeded streams and annual phase ordering.
- `bonds.py` owns the bond contract and pure discounted valuation. The simulation
  supplies the valuation year and market yield; the sovereign service owns
  issuance, coupon accrual, payments, and risk policy. `monetary.Bond` remains available.
- `sovereign.py` owns sovereign debt issuance, funding/refinancing, coupon accrual,
  pro-rata debt service, spreads/market access, and default execution.
  `MonetarySimulation` retains delegating entry points and coordinates when
  these workflows run, rather than implementing them.
- `reporting.py` owns read-only history snapshots, sector balance sheets, resident
  exports, and living-standard statistics. `accounts.py` supplies shared
  institutional account names, re-exported from their original modules.
- `exports.py` builds detached contract rows and scenario settings without UI or
  serialization dependencies. The UI chooses CSV/JSON presentation.
- UI modules render and collect inputs; economic calculations belong in the
  model modules so they can be tested without a running dashboard.

Prefer extending the responsible module over adding unrelated behavior to the
simulation coordinator. Avoid speculative abstractions: introduce interfaces
when there is an actual alternative implementation to support.

### Applying SOLID without unnecessary hierarchies

- **Single responsibility:** keep policy calculations, deposit accounting,
  orchestration, read-only projections, export schemas, and UI concerns in their
  respective modules. A simulation change should not require presentation code.
- **Open/closed:** extend the responsible sector or policy function instead of
  adding unrelated branches to the coordinator. Preserve public entry points
  when moving implementations.
- **Liskov substitution:** preserve input/output contracts and accounting
  invariants during refactors. Do not introduce inheritance solely for reuse;
  there are currently no interchangeable simulation subclasses to maintain.
- **Interface segregation:** pure credit policy consumes a frozen borrower
  observation; bond valuation consumes only a contract, year, and yield.
  Bank limits consume only frozen balance-sheet and constraint observations.
  None needs the full mutable simulation or a dashboard dependency.
- **Dependency inversion:** economic policy and bookkeeping must not import
  presentation frameworks or depend on the concrete simulation coordinator.
  The coordinator supplies state to these independent calculations.

`tests/test_architecture.py` enforces domain/presentation separation, narrow
policy dependencies, delegating sector entry points, and no runtime import cycles using static
import inspection. Type-checking-only annotations may refer back to model
types without creating runtime dependencies. These tests run in the existing
CI regression suite; they complement behavioral tests rather than claiming
to prove every aspect of SOLID automatically.

### Static structural compatibility

`python -m mypy` checks `tests/typecheck_contracts.py`: substitution witnesses
for all 12 sector contracts against both `MonetarySimulation` and standalone
hosts, plus production market, energy, skill, and firm-observation collaborators.
No casts or ignored compatibility errors are used in these witnesses.
The pinned checker runs in the existing CI matrix.

The gate also checks the complete implementation bodies of `bank_policy.py`,
`bonds.py`, `credit.py`, `ledger.py`, `market_clearing.py`, `reconciliation.py`, and
`validation.py`. Those modules reject untyped/incomplete definitions, untyped
calls, unparameterized generics, and inferred `Any` returns.

This remains incremental, not a claim that all implementation bodies are
statically checked. `follow_imports = "silent"` loads other imported member types
while leaving diagnostics inside those other implementations outside this gate.
Existing untyped members can still introduce `Any`; runtime accounting and seeded
regression tests remain necessary. Extend checked source coverage deliberately
rather than masking errors or claiming full type safety. Flow mappings include
`None` because missing observations are part of the reporting contract, not
numeric zero. Reconciliation accepts that shared mapping, ignores unrelated
missing observations, and explicitly rejects missing required financial amounts
without mutating its inputs.

`FirmContext` explicitly declares the market's live mutable price/output/frontier
state, account access, capital use rights, observations, and credit operations.
Its `ProductionEnergy` and `WorkerSkills` collaborators expose only the operations
needed during production. The market requires an opening price instead of
probing a partially initialized coordinator. Standalone composition tests compare
startup, production, purchasing, closing, and RNG state with the production host
for three seeds; failure/reentry tests conserve deposits, inventories, capital,
and stable firm identities.

## Changing configuration

Add a typed field and default to `MonetaryConfig`. Validation derives boolean,
integer, string, and numeric type checks from the dataclass fields. Add bounded
fractions to `_FRACTION_FIELDS`, strictly positive settings to `_POSITIVE_FIELDS`,
and cross-field rules to `validate_config`.

Configuration construction alone does not validate a candidate. Simulation
creation and policy updates validate before applying it. Initial conditions
require a new scenario; rejected policy updates must leave the current settings,
wages, accounts, and policy log unchanged.

## Education and goods-market boundaries

`EducationContext` exposes live residents/provider balances, settings, flows,
prices/frontier, and transfers. `EducationMarket` supplies material purchases and
adopted workplace technology only, without lifecycle, hiring, or credit APIs.
The service keeps the original independent RNG and the existing rule that
learning follows production. Standalone hosts are compared with the production
service for three seeds, including learner selection, payments, materials,
completion events, and RNG state.

`market_clearing.py` owns pure price-weighted basket allocation and stockout
redistribution. It accepts immutable seller observations and returns read-only,
detached demand/spending mappings plus actual cash and units. `FirmMarket.buy`
retains offer validation, account cash limits, payment execution, inventory/sales
mutation, and buyer projections. Seller iteration and floating-point order are
preserved. The other firm workflows remain in `firms.py`; this extraction does
not introduce an alternative scheduler or duplicate physical/accounting state.

## Regression expectations

Preserve seeded behavior and existing import paths during structural changes.
Test invalid input as well as successful scenarios. For economic changes, verify
money, government debt, inventory, and energy accounting identities, not just
individual output values. Keep new tests deterministic and independent of
wall-clock timing.

## Deposit accounting

`MonetarySimulation.accounts` and `.transactions` expose the ledger's live
balances and bounded journal for compatibility. `transfer`, `log`, and
`bank_payment` remain simulation entry points; sector modules need not know
the ledger implementation.

The ledger takes an explicit step number instead of depending on a simulation
or clock. Transfers check both accounts before changing either balance. They
cap payment at the payer's available deposits; credits and debits respectively
create and destroy deposits. Invalid amounts and overflowing destination
balances are rejected before mutation. Non-cash events use `record` without
changing balances.

Loan eligibility, money caps, reserves, debt contracts, and annual flow totals
remain simulation responsibilities, not ledger policy. Preserve the simulation's
batch lock when changing these multi-operation workflows; a journal entry alone
does not make a whole year transactional or provide rollback after a failed run.

An exception or interruption during an annual step marks the economy as
`failed` and clears its in-progress year flag. The original exception propagates.
Subsequent `step`, `advance`, and `update_policy` calls reject the failed economy:
create/reset the scenario instead. This is quarantine, not rollback; deposits,
contracts, and random streams may already have advanced. Low-level accounting
methods are not recovery APIs. The dashboard pauses playback, disables advancement,
and avoids reporting partially updated accounts until reset.

## Scenario interventions

Use `request_government_default`, `cancel_government_default`,
`request_energy_shock`, and `cancel_energy_shock` rather than assigning pending
flags in integrations. These methods acquire the same lock as `advance`, wait
for an active batch to finish, and reject failed economies before mutation.
Repeated queue/cancel requests are idempotent; default requests still require
outstanding government debt. Cancellation affects only queued interventions,
not defaults already executed or energy shocks already active.

Queueing does not consume randomness, move money, or advance time. The next
annual step applies the intervention using the active policy. Streamlit callbacks
handle rejection notices and playback state; those UI concerns stay outside
the model.

## Sovereign debt responsibility boundary

`SovereignDebtService` follows the existing sector-component composition pattern.
It operates on the coordinator's live accounts, bond contracts, and annual
flows; it does not cache contract lists or maintain parallel debt balances.
This preserves existing access to `sim.bonds` and the public debt query and
servicing methods. Contract valuation remains a separate pure calculation.

The coordinator calls `sovereign.begin_year()` after entering the new year and
before other annual transactions. This decays the reputation penalty and
executes a queued default in the same order as before the extraction. Mandatory
service still precedes discretionary budget allocation; repeated servicing
does not double-accrue coupons, and matched refinancing cannot fund unrelated
spending above the debt ceiling.

Bank payments and treasury transfers continue through existing deposit operations,
so debt service and default workflows retain their matching money, debt, bank
equity, income, and flow entries. The component does not introduce another lock
or attempt rollback: annual updates and intervention requests remain protected
by the coordinator's batch lock. Direct low-level service calls require the
same caller-side serialization as other sector operations.

## Household loan servicing boundary

`HouseholdLoanService` services the coordinator's live loans rather than keeping
an independent contract list. The annual coordinator invokes servicing in the
same position as before: after production and before taxes and government
funding. New loans are not serviced in their issuance year. Interest is paid
before principal, and missed payments reset only after successful servicing.

Recovery sells bonds and productive assets at the configured haircut, limited by
the production holding sector's deposits. Bond face value and coupon arrears
transfer to the buyer without changing sovereign debt; capital changes ownership
without disappearing. Collected loan payments destroy deposits through the
existing bank payment operation. Residual losses are journaled as non-cash
write-offs, not payments.

Estate settlement uses the same resolution path with `borrower_default=False`,
so death does not increment the resident's default history. The loan component
also collects immutable borrower facts and originates contracts, applying shared
bank-capacity checks through the simulation facade. The coordinator retains
the batch lock; pure eligibility/rate calculations remain in `credit.py`.
Direct servicing calls, like other sector workflows, require caller-side
serialization.

### Fiscal and business-credit host contracts

`FiscalContext` declares only fiscal state, resident/wealth observations, live
allocation shares, transfers, mandatory debt servicing, and capital purchases.
Capital purchases return actual `(units, payment)`; nominal demand still records
the desired envelope. It does not expose a market, RNG, or annual scheduler.

`BusinessCreditContext` declares live firm loans, the independent deposit ledger,
bank capacity, repayment/write-off operations, and `BusinessCreditMarket`.
The market contract exposes only firm lookup and failure, not its production,
pricing, hiring, or purchase workflows. A host's failure operation must resolve
all loans for the failed firm; the existing snapshot-removal guard remains.
Both services accept structural hosts without importing the concrete simulation.
Standalone slotted-host tests complement the seeded accounting regressions.

Household underwriting accepts immutable borrower observations in `credit.py`.
`HouseholdCreditContext` separately declares resident/loan observations, live
collateral valuations, bank capacity, deposit operations, and producer capital
ownership. It exposes no production, sovereign-policy, RNG, or scheduling
interface. Standalone-host tests cover matching credit/deposits, partial bond
recovery, capital conservation, estate/default distinctions, and non-cash losses.
Do not merge household recovery dependencies into fiscal or business contracts
merely because the production coordinator implements all three.

## Fiscal execution boundary

`FiscalPolicy` operates on the coordinator's live treasury, budget allocations,
expenditure totals, and resident payment observations. It does not cache a
budget or keep a second set of accounts. `reset_flows()` delegates budget
initialization, while `collect_taxes`, `prepare_budget`, and `pay_policies`
retain their simulation entry points.

Tax rates remain pure calculations in `economics.py`; actual cash collection
is limited by resident deposits, with unpaid assessments reported separately.
Negative net wealth is not taxed. Budget preparation first services sovereign
debt, then applies the shared allocation rules to the remaining treasury cash.
Unused pension funds and unallocated shares stay with government rather than
implicitly funding another policy.

The coordinator's investment phase invokes `fiscal.invest_public()` before
private investment, preserving goods rationing and random draw order. Public
spending records actual purchases and newly added capital; desired spending
still contributes to nominal demand even when goods supply is insufficient.
`buy_capital` remains the shared purchase/accounting operation, and sovereign
funding stays in `SovereignDebtService`. As with the other sector components,
direct fiscal calls require caller-side serialization.

## Population and estate boundary

`DemographicSystem` uses the live population, account mapping, contracts, and
existing simulation RNG. Initial ages and healthcare preferences retain their
independent seeded streams. Annual updates preserve draw order: observe risks
for the opening cohort, draw deaths in population order, settle estates, then
age survivors and draw their births. Preference draws occur only for actual
newborns, which are appended after the survivor loop and never age in their
birth year.

Estates resolve household debt before dividing remaining deposits, productive
capital, bond face value, and coupon arrears among surviving direct children.
Simultaneously deceased children cannot inherit. Unclaimed cash and capital
go to government; government bonds in an unclaimed estate are cancelled rather
than recorded as cash receipts. Empty cohorts retain missing expected-risk
observations and consume no draws.

Healthcare-specific probabilities stay in the healthcare policy boundary; the
demographic component consumes those risks without choosing coverage or changing
healthcare policy. The coordinator retains annual phase ordering and the batch
lock, while `demographics`, `settle_estates`, and `mortality_observations` remain
compatible public entry points.

## Healthcare responsibility boundary

`HealthcareSystem` uses the coordinator's live mortality multiplier, resident
coverage observations, provider account, configuration, and annual flows. Public
protection responds gradually to real healthcare funding per resident, with the
existing floor and response rate. Probability calculations remain pure in
`economics.py`; explicit risk-factor overrides and public/private simulation
query methods remain compatible.

Private premium quotes include age loading; coverage selection applies price
indexation and tests affordability against liquid deposits, not net wealth.
Public-only, adaptive preference/risk-reduction, and private-if-affordable
strategies preserve their existing behavior. Premium payments transfer deposits
to the healthcare provider; provider income redistributes a fixed share of its
opening cash without creating money.

The coordinator still schedules income recycling before coverage selection
and healthcare updates before demographic draws. Selection and protection
updates consume no randomness. Demographic mortality observations use the same
pre-death cohort and actual coverage choices; they are not recomputed from
survivors. Direct healthcare workflows require caller-side serialization, like
the other sector components.

`HealthcareContext` exposes only read-only references to population, balances,
spending, prices, and settings, plus mutable protection/flow state and a
deposit-conserving transfer operation. It deliberately excludes randomness,
credit, and market APIs. `DemographicContext` separately declares writable
population/identity/public-capital state, estate contracts, transfers, mortality
queries, and delegated loan recovery. Its `DemographicRandom` protocol requires
only scalar `rand` and `uniform` draws, preserving compatibility with the
existing NumPy stream without depending on NumPy's entire interface.

Neither service imports or annotates the concrete coordinator. Slotted standalone
hosts test coverage/payment equivalence, live policy/population replacement,
death-before-birth draw ordering, endowment conservation, and recovery before
inheritance. Structural contracts do not move locking or failure quarantine into
sector services; those remain host responsibilities.

## Business lending responsibility boundary

`BusinessLoanService` operates on live firm contracts and existing deposit
operations. Origination validates requests before state changes, requires an
active profitable firm without troubled debt, and applies sales/exposure,
stressed-profit, and bank-wide capacity limits before creating a matching loan
and deposit. Existing contract terms do not change with policy updates.

Servicing skips the issuance year and pays interest before principal. Firm
failure remains a production-sector workflow: `FirmMarket.fail` liquidates
inventory, calls the delegating `resolve_firm_debt` entry point, scraps unsold
goods, and closes the firm. The lending component does not duplicate physical
liquidation or firm-entry policy. Resolution collects available cash and journals
residual principal/interest as non-cash losses, not deposit destruction.

Failure resolves all of a firm's loans, so the servicing snapshot must skip
contracts already removed by that workflow. Preserve this guard when changing
servicing to avoid resolving the same firm twice. `originate_firm_loan`,
`service_firm_loans`, and `resolve_firm_debt` remain compatible simulation entry
points; direct calls require caller-side serialization.

## Bank balance-sheet and distribution boundary

`BankingSystem` reads live reserves, deposit liabilities, household/business
loan lists, and bank-held bond contracts. Book equity includes unpaid interest
and market-valued bond claims. Prudential equity excludes uncollected loan
interest and bond premiums, but retains bond valuation losses. Neither query
mutates contracts or caches valuations across policy/account changes.

Lending capacity applies capital, reserves, and broad-money caps to all loans
and bank-held bond principal at the existing 100% risk weight. A base-money cap
limits reserve issuance, not deposit-creating lending; a zero cap disables the
ceiling. Non-positive prudential equity blocks new credit even when ratios
are zero.

`BankingSystem` collects fresh immutable observations for each decision;
`bank_policy.py` computes limits without accounts, contracts, configuration
objects, or coordinator access. Do not retain these observations between
transactions: policy updates and payments must be visible to the next decision.
The policy tests cover each binding constraint and compare the extracted rules
with the original formulas across 540 balance-sheet/constraint combinations.

Dividend policy uses excess prudential equity above initial bank capital and
checks post-distribution capital, liquidity, and broad-money headroom. Payments
create resident deposits against bank equity without changing reserves, and
record personal income and bank distributions separately. The coordinator
continues to recycle healthcare provider income before bank distributions.
Money issuance remains an authority operation and credit contracts remain
owned by their respective components. Direct dividend execution requires
caller-side serialization, like other sector workflows.

## Banking and sovereign host contracts

`BankingContext` contains read-only balance-sheet observations, live contract
collections, valuations, and dividend-credit dependencies. It does not require
sovereign workflow or production services. `SovereignContext` separately declares
treasury contracts and default state, resident observations, valuations, bank
capacity, and financing/payment operations. Neither references the concrete
simulation, even for type annotations.

Standalone hosts test dividend/equity symmetry without reserve creation,
household transfers versus bank deposit creation, matched refinancing at the
debt ceiling, non-cash default, market-exclusion boundaries, and live financing
settings. The existing seeded accounting tests still exercise the production
coordinator. Host contracts preserve live state and caller-side serialization;
they do not introduce new cached balances or independent monetary authorities.

## Household spending responsibility boundary

`HouseholdSpending` uses current resident deposits, the firm market, credit entry
points, and the existing simulation RNG. Household investment applies only to
working-age residents. Credit requests are scaled to bank capacity and available
goods before origination, while funded cash offers still expose unmet demand.
The market determines paid amounts and actual goods quantities; the aggregate
price index must not be used to infer physical purchases.

Investment risk reduces newly formed capital, not deposits or existing assets.
Preserve one risk draw per eligible adult in population order even when no goods
are purchased; omitting those draws would change subsequent seeded demographic
outcomes. Consumption includes all residents, scales cash demand by the policy
rate, and records actual paid cash and purchased units without drawing randomness.

`MonetarySimulation.invest` remains the public investment phase: fiscal public
investment runs before household investment. `consume` remains a compatible
delegating entry point. Shared capital purchases and lending operations remain
behind their existing simulation interfaces, and direct spending workflows
require caller-side serialization.

## Spending and energy dependencies

`HouseholdSpendingContext` declares resident cash observations, nominal demand,
flow entries, underwriting/origination operations, and a scalar investment RNG.
`HouseholdGoodsMarket` exposes only live inventory/price offers and purchases
returning actual `(payment, units)` for each offered account. It does not expose
the firm's production, hiring, innovation, or failure workflows.

`EnergyContext` declares settings, seed/year, output, accounts, residents, flow
entries, and transfers. `EnergyBuyer` declares only firm identity and energy
observations. No concrete firm class, goods market, bank, or fiscal service is
required. The energy component retains its existing independently seeded RNG.
Standalone tests compare its six-year shock quotes/events with the production
simulation and verify payment conservation and both physical energy identities.
Spending tests preserve the exact investment draw count with zero and positive
inventory; consumption consumes no randomness.

## Technology responsibility boundary

`TechnologySystem` owns frontier productivity, trend growth, and breakthrough
policy. It compounds frontier changes before calling the goods market's
research/adoption workflow, then reports total realized growth including any
market discoveries. Frontier events retain the original next-year convention
and bounded journal.

The coordinator still creates and exposes the independent technology RNG and
technology state for compatibility. Disabled frontier discoveries consume no
draws; enabled discoveries use only that dedicated stream. No demographic,
investment, or sector RNG is replaced or reseeded by this component.
`effective_productivity` and `advance_technology` remain simulation entry points.

The technology component depends on the structural `TechnologyContext` protocol,
not `MonetarySimulation`, even for type annotations. The host provides live
technology state, immutable settings, its dedicated RNG, flow entries, journal,
and the one-method `InnovationMarket` protocol. No account, population, credit,
or annual orchestration interface is required. Read-only properties allow hosts
to expose collaborators without permitting the service to replace them; frontier
index and discovery count remain explicitly writable. Protocols impose no base
class or runtime inheritance requirement. A slotted standalone host exercises
the same service in tests, including live policy changes and bounded events.

## Reporting boundaries

Reports return fresh dictionaries without changing economic state, recording
transactions, or consuming random draws. `reporting.snapshot(sim)` builds an
observation; `sim.record()` is the explicit history-write boundary.
`sim.balance_sheets()`, `sim.person_rows()`, and `sim.living_standards()` remain
compatible entry points for the dashboard and existing callers.

Living-standard statistics accept just a population and trade price. Evaluate
them before demographics and keep the results in the year's flows: recomputing
from survivors would change the observation cohort. Likewise, retain `None`
for missing ratios and for conventional Gini with negative net wealth instead
of substituting artificial zeros.

Reporting does not acquire a simulation lock or promise a concurrent snapshot.
Call it between mutations, or under the simulation's existing batch lock.

Exports follow the same read-serialization requirement. `contract_rows` and
`scenario_settings` return fresh, detached dictionaries, including nested event
and policy records, so editing a payload cannot alter the economy. Scenario JSON
retains its existing schema and documents the run, not a full save-state checkpoint.
Firm, education, energy, and sovereign event journals each retain at most 1,000
records; failed firm objects are still retained for identities and reporting.

## Household underwriting

`BorrowerState` is a frozen observation of income, collateral room, existing
debt service, eligibility, and default history. `credit.risk_score` and
`credit.loan_quote` use only that observation and immutable configuration;
they do not access accounts, draw randomness, or change contracts.

`MonetarySimulation.borrower_risk` and `.loan_quote` retain the public entry
points and delegate observation collection to the household loan component.
Quotes return `(room, rate, score)`;
the year is the proposed issuance year (`step_count + 1`), including at startup.
Cooldown exclusion includes its final year. A rejected borrower still receives
the modeled rate and score, but has zero borrowing room.

Borrower room is not bank lending capacity. Origination separately enforces
capital, reserves, and money caps before creating deposits and contracts.
Keep these responsibilities separate when changing credit policy; unit tests
can exercise underwriting without constructing an economy.

## Public input validation

`validation.py` supplies shared amount and count checks. Invalid monetary or
physical requests raise `ValueError` before changing state; booleans are not
numeric requests. Transfers retain their small rounding tolerance.

Simulation seeds must be integers in NumPy's range, `0` through `2**32 - 1`.
Batch sizes must be non-negative integers; `advance(0)` is a no-op. History
and journal limits accept non-negative integers, with `0` disabling retention
and `None` allowing unbounded retention. Avoid `None` for long-running sessions
unless unbounded memory use is intentional.

Energy allocation validates total planned output, total energy demand, and
prospective supply/index values before changing state or consuming random draws
or queued shocks. Valid individual numbers do not guarantee finite aggregates.
It also quotes and validates scarcity prices and quotas before committing the
allocation. If a quote overflows, pending/active shocks, event retention, supply,
quotas, and annual flows stay unchanged; any tentative energy RNG draw is restored.
A corrected retry therefore matches a run without the rejected quote. This
validation guarantee is local to energy allocation, not rollback for a whole
annual step or for already completed sector payments.
