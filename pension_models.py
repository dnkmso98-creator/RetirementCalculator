from dataclasses import dataclass
from typing import Optional


@dataclass
class DefinedBenefitPension:
    """
    Fx ITP2 eller offentlig pension som fast årligt beløb (brutto)
    """
    name: str
    annual_amount_at_start: float  # brutto/år i dagens kroner
    start_age: float               # alder hvor udbetalingen starter
    end_age: float = 120.0         # kan være 120 som "livsvarig"
    indexation: float = 0.0        # evt. årlig regulering (reel eller nominelt)


@dataclass
class CapitalAccount:
    name: str
    balance_now: float
    annual_return: float
    annual_contribution: float = 0.0
    contrib_stop_age: float = 65.0
    tax_on_withdrawal: float = 0.0
    priority: int = 0
    withdraw_start_age: float = 0.0   # alder hvor vi må begynde at hæve fra kontoen
    withdraw_end_age: float = 120.0   # alder hvor vi senest hæver (kan overskrives dynamisk)


@dataclass
class PersonConfig:
    current_age: float
    horizon_age: float
    work_gross_income: float       # årlig bruttoløn i SEK
    itp2_years_in_plan: float
    itp2_has_full_30_years: bool = False

    # Årlig lønvækst i %
    salary_growth: float = 0.0  # gemmes som procent (fx 2.0 = 2 %)

    # Aldersafhængig reduktion i forbrug (procent)
    reduce_70: float = 0.0
    reduce_75: float = 0.0
    reduce_80: float = 0.0

    # Engangsudbetaling
    private_lump_age: float = 65.0
    private_lump_amount: float = 0.0

    # Separate skattesatser
    income_tax_rate_pension: Optional[float] = None  # fraktion, fx 0.30
    income_tax_rate_work: Optional[float] = None     # fraktion, fx 0.49

    # Fallback: generel effektiv skat hvis ingen separate satser er givet
    income_tax_rate: float = 0.30


# =========================
#   HJÆLPERE – ITP2/ITPK
# =========================

def estimate_itp2_annual_pension_at_65(
    slutlon_arlig: float,
    years_in_itp2_at_65: float,
    full_years: float = 30.0,
    ibb: float = 80600.0  # kan justeres
) -> float:
    """
    Grov ITP2-formel:
      - 10 % af løn op til 7,5 IBB
      - 65 % af løn mellem 7,5–20 IBB
      - 32,5 % af løn mellem 20–30 IBB
      - Proportionelt efter antal år i planen (full_years=30)
    """
    up_to_7_5 = 7.5 * ibb
    up_to_20 = 20.0 * ibb
    up_to_30 = 30.0 * ibb

    l = slutlon_arlig

    base1 = min(l, up_to_7_5)
    base2 = max(0.0, min(l, up_to_20) - up_to_7_5)
    base3 = max(0.0, min(l, up_to_30) - up_to_20)

    yearly_pension_full = (
        0.10 * base1 +
        0.65 * base2 +
        0.325 * base3
    )

    factor = min(1.0, years_in_itp2_at_65 / full_years)
    return yearly_pension_full * factor


def estimate_itpk_future_capital(
    current_age: float,
    retire_age: float,
    current_salary: float,
    annual_salary_growth: float,
    annual_return: float,
    contribution_rate: float = 0.02
) -> float:
    """
    Enkelt model: hvert år indbetales 2 % af lønnen (som vokser med annual_salary_growth)
    og får afkast annual_return.
    """
    age = current_age
    capital = 0.0
    salary = current_salary

    while age < retire_age:
        contribution = contribution_rate * salary
        capital = (capital + contribution) * (1 + annual_return)
        salary *= (1 + annual_salary_growth)
        age += 1.0

    return capital
