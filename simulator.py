from typing import List, Dict, Optional
from copy import deepcopy

from pension_models import (
    PersonConfig,
    CapitalAccount,
    DefinedBenefitPension,
)


# =========================
#   HJÆLPER: ITP2 SKALERING
# =========================

def _effective_itp2_annual(
    person: PersonConfig,
    pension: DefinedBenefitPension,
    retirement_age: float,
) -> float:
    """
    Skalerer Alecta-ITP2-beløbet ned, hvis du stopper med at arbejde
    før den alder, Alecta-beløbet er beregnet til (pension.start_age).
    Bruger 'itp2_years_in_plan' = år i ITP2 ved 65.
    """
    base_annual = pension.annual_amount_at_start

    years_at_65 = getattr(person, "itp2_years_in_plan", None)
    if years_at_65 is None or years_at_65 <= 0:
        return base_annual

    alecta_age = pension.start_age  # fx 60 år

    # ITP2-år hvis du arbejder helt til Alecta-alderen
    years_at_alecta_age = years_at_65 - (65.0 - alecta_age)
    # ITP2-år hvis du stopper ved retirement_age
    years_at_retire = years_at_65 - (65.0 - retirement_age)

    years_at_alecta_age = max(0.0, years_at_alecta_age)
    years_at_retire = max(0.0, min(years_at_retire, years_at_65))

    if years_at_alecta_age <= 0:
        return base_annual

    scale = years_at_retire / years_at_alecta_age
    scale = max(0.0, min(1.0, scale))  # clamp 0–1

    return base_annual * scale


# =========================
#   HOVEDSIMULATOR
# =========================

def simulate_plan(
    person: PersonConfig,
    retirement_age: float,
    target_net_withdrawal_per_year: float,
    capital_accounts: List[CapitalAccount],
    pensions: List[DefinedBenefitPension],
    verbose: bool = False,
) -> Dict[str, float]:
    """
    Simulerer år for år om planen holder.
    Lønnen vokser med person.salary_growth % pr. år frem til retirement_age.
    Returnerer:
      - 'min_balance'    = laveste samlede kapital i løbet af perioden
      - 'ending_balance' = samlet kapital ved horizon
      - 'failed'         = 1 hvis en konto er gået i minus/ikke kan dække forbruget, ellers 0
    """
    accounts = deepcopy(capital_accounts)

    # Engangsudbetaling til privat pension
    lump_age = getattr(person, "private_lump_age", None)
    lump_amount = getattr(person, "private_lump_amount", 0.0)
    lump_done = False

    age = person.current_age
    total_min_balance = float("inf")

    # Fælles skatte-satser
    base_rate = getattr(person, "income_tax_rate", 0.30)
    pension_rate = getattr(person, "income_tax_rate_pension", None) or base_rate
    work_rate = getattr(person, "income_tax_rate_work", None) or base_rate

    # 🔹 Lønvækst-setup
    current_salary = person.work_gross_income
    salary_growth_rate = getattr(person, "salary_growth", 0.0) / 100.0

    while age < person.horizon_age:
        # 0) Engangsudbetaling (fx dansk privat pension ved 65)
        if (not lump_done) and lump_amount > 0 and lump_age is not None and age >= lump_age:
            target_acc = None
            for acc in accounts:
                if acc.name == "Privat pension":
                    target_acc = acc
                    break
            if target_acc is None and accounts:
                target_acc = accounts[0]  # fallback
            if target_acc:
                target_acc.balance_now += lump_amount
            lump_done = True

        # 1) Løn, hvis stadig arbejdende (med lønvækst)
        if age < retirement_age:
            gross_income = current_salary
        else:
            gross_income = 0.0

        # 2) Pensioner (ITP2 + Allmän + evt. andre DB-ordninger)
        gross_pension = 0.0
        for p in pensions:
            if p.name == "ITP2":
                align = getattr(person, "itp2_align_with_retire", False)
                if align:
                    base_start = max(retirement_age, 55.0)
                else:
                    base_start = max(p.start_age, 55.0)

                duration = p.end_age - p.start_age
                p_start_age = base_start
                p_end_age = p_start_age + duration

                effective_annual = _effective_itp2_annual(person, p, retirement_age)
                annual_at_start = effective_annual
            else:
                p_start_age = p.start_age
                p_end_age = p.end_age
                annual_at_start = p.annual_amount_at_start

            if p_start_age <= age < p_end_age:
                years_since_start = age - p_start_age
                pension_this_year = annual_at_start * (
                    (1 + p.indexation) ** max(0, int(years_since_start))
                )
                gross_pension += pension_this_year

        # 3) Kapital-opdatering (afkast + indbetalinger)
        for acc in accounts:
            contribution = acc.annual_contribution if age < acc.contrib_stop_age else 0.0
            acc.balance_now = (acc.balance_now + contribution) * (1 + acc.annual_return)

        # 3.5) Fast årlig privat pensionsudbetaling (flatrate i 10 år)
        private_pension_net_fixed = 0.0
        priv_acc = None
        for acc in accounts:
            if acc.name == "Privat pension":
                priv_acc = acc
                break

        if priv_acc is not None:
            start_a = getattr(priv_acc, "withdraw_start_age", person.current_age)
            end_a = getattr(priv_acc, "withdraw_end_age", person.horizon_age)
            if start_a <= age < end_a and priv_acc.balance_now > 1e-6:
                years_left = max(1.0, end_a - age)
                # Træk sådan at hele saldoen forsvinder over de resterende år
                gross_planned = priv_acc.balance_now / years_left
                priv_acc.balance_now -= gross_planned
                private_pension_net_fixed = gross_planned * (1 - priv_acc.tax_on_withdrawal)

        # 2.5 / 3.6) Skat og nettoindkomst
        net_income = (
            gross_income * (1 - work_rate)
            + gross_pension * (1 - pension_rate)
            + private_pension_net_fixed
        )

        # 4) Forbrug (med aldersafhængig reduktion)
        desired_total_net = target_net_withdrawal_per_year

        r70 = getattr(person, "reduce_70", 0) / 100.0
        r75 = getattr(person, "reduce_75", 0) / 100.0
        r80 = getattr(person, "reduce_80", 0) / 100.0

        if age >= 80:
            desired_total_net *= (1 - r70) * (1 - r75) * (1 - r80)
        elif age >= 75:
            desired_total_net *= (1 - r70) * (1 - r75)
        elif age >= 70:
            desired_total_net *= (1 - r70)

        # Hvor meget mangler vi – og evt. overskud?
        capital_net_needed = max(0.0, desired_total_net - net_income)
        surplus_net = max(0.0, net_income - desired_total_net)
        remaining_net_to_fund = capital_net_needed

        # 5) Udtag fra kapital (efter prioritet og withdraw-vindue)
        accounts_sorted = sorted(accounts, key=lambda a: a.priority)

        for acc in accounts_sorted:
            if remaining_net_to_fund <= 0:
                break

            withdraw_start_age = getattr(acc, "withdraw_start_age", person.current_age)
            withdraw_end_age = getattr(acc, "withdraw_end_age", person.horizon_age)

            if age < withdraw_start_age or age >= withdraw_end_age:
                continue

            if acc.tax_on_withdrawal < 1.0:
                gross_needed_from_this = remaining_net_to_fund / (1 - acc.tax_on_withdrawal)
            else:
                gross_needed_from_this = 0.0

            gross_withdraw = min(gross_needed_from_this, acc.balance_now)
            acc.balance_now -= gross_withdraw

            net_from_this = gross_withdraw * (1 - acc.tax_on_withdrawal)
            remaining_net_to_fund -= net_from_this

        # Hvis vi ikke kunne finansiere forbruget dette år -> fail
        if remaining_net_to_fund > 1e-6:
            if verbose:
                print(f"FAIL ved alder {age:.1f}: mangler {remaining_net_to_fund:.0f} SEK net")
            return {
                "failed": 1,
                "min_balance": -1.0,
                "ending_balance": 0.0,
            }

        # 6) Overskud et år → investér i ISK / frie midler
        if surplus_net > 0:
            isk_acc = None
            for acc in accounts:
                if acc.name == "ISK/aktier":
                    isk_acc = acc
                    break
            if isk_acc is None and accounts:
                isk_acc = accounts[0]  # fallback
            if isk_acc:
                isk_acc.balance_now += surplus_net

        total_capital = sum(acc.balance_now for acc in accounts)
        total_min_balance = min(total_min_balance, total_capital)

        # 🔹 Opdater løn til næste år (efter vi har brugt den for dette år)
        if age < retirement_age:
            current_salary *= (1 + salary_growth_rate)

        age += 1.0

    return {
        "failed": 0,
        "min_balance": total_min_balance,
        "ending_balance": sum(acc.balance_now for acc in accounts),
    }


# =========================
#   MAX FORBRUG & TIDLIGSTE PENSION
# =========================

def max_sustainable_net_withdrawal(
    person: PersonConfig,
    retirement_age: float,
    capital_accounts: List[CapitalAccount],
    pensions: List[DefinedBenefitPension],
    lower_guess: float = 0.0,
    upper_guess: float = 2_000_000.0,
    tolerance: float = 100.0,
) -> float:
    """
    Finder max nettoforbrug pr. år (konstant i hele perioden) som er bæredygtigt.
    Binary search mellem lower_guess og upper_guess.
    """
    low = lower_guess
    high = upper_guess
    best = 0.0

    for _ in range(40):
        mid = (low + high) / 2
        res = simulate_plan(person, retirement_age, mid, capital_accounts, pensions)
        if res["failed"] == 0:
            best = mid
            low = mid
        else:
            high = mid
        if high - low < tolerance:
            break

    return best


def earliest_retirement_age(
    person: PersonConfig,
    target_net_withdrawal_per_year: float,
    capital_accounts: List[CapitalAccount],
    pensions: List[DefinedBenefitPension],
    min_age: float,
    max_age: float,
    step: float = 0.5,
) -> Optional[float]:
    """
    Giver den tidligste retire-alder hvor planen fungerer med givet nettoforbrug.
    Simpel søgning med step.
    """
    age = min_age
    while age <= max_age:
        res = simulate_plan(person, age, target_net_withdrawal_per_year, capital_accounts, pensions)
        if res["failed"] == 0:
            return age
        age += step
    return None


# =========================
#   ÅRSVIS BREAKDOWN (TABEL)
# =========================

def simulate_yearly_breakdown(
    person: PersonConfig,
    retirement_age: float,
    target_net_withdrawal_per_year: float,
    capital_accounts: List[CapitalAccount],
    pensions: List[DefinedBenefitPension],
) -> List[Dict[str, float]]:
    """
    Kører samme logik som simulate_plan, men returnerer en liste
    med år-for-år data.
    Lønnen vokser med person.salary_growth % pr. år frem til retirement_age.
    """
    accounts = deepcopy(capital_accounts)

    # Engangsudbetaling
    lump_age = getattr(person, "private_lump_age", None)
    lump_amount = getattr(person, "private_lump_amount", 0.0)
    lump_done = False

    age = person.current_age
    rows: List[Dict[str, float]] = []

    # Fælles skatte-satser
    base_rate = getattr(person, "income_tax_rate", 0.30)
    pension_rate = getattr(person, "income_tax_rate_pension", None) or base_rate
    work_rate = getattr(person, "income_tax_rate_work", None) or base_rate

    # 🔹 Lønvækst-setup
    current_salary = person.work_gross_income
    salary_growth_rate = getattr(person, "salary_growth", 0.0) / 100.0

    while age < person.horizon_age:
        # Heltals-alder til tabel, ITP2, lump sum osv.
        age_year = int(age)

        private_lump_sum_this_year = 0.0

        # Engangsudbetaling ind på kapital – trigges i det år hvor age_year når lump_age
        if (
            not lump_done
            and lump_amount > 0
            and lump_age is not None
            and age_year >= int(lump_age)
        ):
            target_acc = None
            for acc in accounts:
                if acc.name == "Privat pension":
                    target_acc = acc
                    break
            if target_acc is None and accounts:
                target_acc = accounts[0]
            if target_acc:
                target_acc.balance_now += lump_amount
                private_lump_sum_this_year = lump_amount
            lump_done = True

        # 1) Løn (med lønvækst)
        if age_year < retirement_age:
            gross_income = current_salary
        else:
            gross_income = 0.0

        # 2) Pensioner (ITP2 + Allmän + ITPK)
        gross_pension_total = 0.0
        itp2_amount = 0.0
        public_amount = 0.0
        itpk_amount = 0.0

        for p in pensions:
            if p.name == "ITP2":
                align = getattr(person, "itp2_align_with_retire", False)
                if align:
                    base_start = max(retirement_age, 55.0)
                else:
                    base_start = max(p.start_age, 55.0)

                duration = p.end_age - p.start_age
                p_start_age = base_start
                p_end_age = p_start_age + duration

                effective_annual = _effective_itp2_annual(person, p, retirement_age)
                annual_at_start = effective_annual
            else:
                p_start_age = p.start_age
                p_end_age = p.end_age
                annual_at_start = p.annual_amount_at_start

            if p_start_age <= age_year < p_end_age:
                years_since_start = age_year - p_start_age
                pension_this_year = annual_at_start * (
                    (1 + p.indexation) ** max(0, int(years_since_start))
                )
                gross_pension_total += pension_this_year

                if p.name == "ITP2":
                    itp2_amount += pension_this_year
                elif p.name.lower().startswith("allmän") or p.name.lower().startswith("allman"):
                    public_amount += pension_this_year
                elif p.name == "ITPK":
                    itpk_amount += pension_this_year

        # 3) Kapital-opdatering
        for acc in accounts:
            contribution = acc.annual_contribution if age_year < acc.contrib_stop_age else 0.0
            acc.balance_now = (acc.balance_now + contribution) * (1 + acc.annual_return)

        # 3.5) Fast privat pensionsudbetaling (flatrate)
        private_pension_net_fixed = 0.0
        priv_acc = None
        for acc in accounts:
            if acc.name == "Privat pension":
                priv_acc = acc
                break

        if priv_acc is not None:
            start_a = getattr(priv_acc, "withdraw_start_age", person.current_age)
            end_a = getattr(priv_acc, "withdraw_end_age", person.horizon_age)
            if start_a <= age_year < end_a and priv_acc.balance_now > 1e-6:
                years_left = max(1.0, end_a - age_year)
                gross_planned = priv_acc.balance_now / years_left
                priv_acc.balance_now -= gross_planned
                private_pension_net_fixed = gross_planned * (1 - priv_acc.tax_on_withdrawal)

        # 2.5) Skat og nettoindkomst
        net_income = (
            gross_income * (1 - work_rate)
            + gross_pension_total * (1 - pension_rate)
            + private_pension_net_fixed
        )

        # 4) Forbrug med reduktioner
        desired_total_net = target_net_withdrawal_per_year

        r70 = getattr(person, "reduce_70", 0) / 100.0
        r75 = getattr(person, "reduce_75", 0) / 100.0
        r80 = getattr(person, "reduce_80", 0) / 100.0

        if age_year >= 80:
            desired_total_net *= (1 - r70) * (1 - r75) * (1 - r80)
        elif age_year >= 75:
            desired_total_net *= (1 - r70) * (1 - r75)
        elif age_year >= 70:
            desired_total_net *= (1 - r70)

        # Hvor meget mangler vi – og evt. overskud?
        capital_net_needed = max(0.0, desired_total_net - net_income)
        surplus_net = max(0.0, net_income - desired_total_net)
        remaining_net_to_fund = capital_net_needed

        accounts_sorted = sorted(accounts, key=lambda a: a.priority)
        capital_net_withdraw = 0.0
        extra_private_pension_net = 0.0

        # 5) Udtag fra kapital (udover den faste privat pension)
        for acc in accounts_sorted:
            if remaining_net_to_fund <= 1e-9:
                break

            withdraw_start_age = getattr(acc, "withdraw_start_age", person.current_age)
            withdraw_end_age = getattr(acc, "withdraw_end_age", person.horizon_age)

            # VIGTIGT: brug den faktiske alder (float) til vinduet,
            # så vi ikke låser ISK i år 1 pga. afrunding.
            if age < withdraw_start_age or age >= withdraw_end_age:
                continue

            if acc.tax_on_withdrawal < 1.0:
                gross_needed_from_this = remaining_net_to_fund / (1 - acc.tax_on_withdrawal)
            else:
                gross_needed_from_this = 0.0

            gross_withdraw = min(gross_needed_from_this, acc.balance_now)
            acc.balance_now -= gross_withdraw

            net_from_this = gross_withdraw * (1 - acc.tax_on_withdrawal)
            remaining_net_to_fund -= net_from_this
            capital_net_withdraw += net_from_this

            if acc.name == "Privat pension":
                extra_private_pension_net += net_from_this

        # total privat pensionsudbetaling (fast + evt. ekstra)
        private_pension_withdraw = private_pension_net_fixed + extra_private_pension_net

        # 6) Overskud ind på ISK
        if surplus_net > 0:
            isk_acc = None
            for acc in accounts:
                if acc.name == "ISK/aktier":
                    isk_acc = acc
                    break
            if isk_acc is None and accounts:
                isk_acc = accounts[0]
            if isk_acc:
                isk_acc.balance_now += surplus_net

        # 7) Total kapital + ISK-saldo
        total_capital = sum(acc.balance_now for acc in accounts)
        isk_balance = 0.0
        for acc in accounts:
            if acc.name == "ISK/aktier":
                isk_balance = acc.balance_now
                break

        # 8) Byg række til output – alder som helt år
        row = {
            "age": age_year,
            "gross_income": gross_income,
            "itp2": itp2_amount,
            "public_pension": public_amount,
            "itpk": itpk_amount,
            "private_pension_withdraw": private_pension_withdraw,
            "private_lump_sum": private_lump_sum_this_year,
            "capital_net_withdraw": capital_net_withdraw,
            "capital_end_of_year": total_capital,
            "isk_balance": isk_balance,
            "failed_this_year": 1 if remaining_net_to_fund > 1e-6 else 0,
        }

        rows.append(row)

        # 9) Hvis vi ikke kunne finansiere forbruget dette år -> stop
        if remaining_net_to_fund > 1e-6:
            break

        # 🔹 Opdater løn til næste år (efter vi har brugt den for dette år)
        if age_year < retirement_age:
            current_salary *= (1 + salary_growth_rate)

        age += 1.0

    return rows


# =========================
#   HEATMAP
# =========================

def compute_heatmap(
    person: PersonConfig,
    base_capital_accounts: List[CapitalAccount],
    base_pensions: List[DefinedBenefitPension],
    min_retire_age: float = 50.0,
    max_retire_age: float = 70.0,
    min_net_month: float = 40_000.0,
    max_net_month: float = 70_000.0,
    net_step: float = 5_000.0,
) -> Dict[str, object]:
    """
    Bygger et heatmap-grid:
      - x = pensionsalder (HELE år)
      - y = nettoforbrug pr. måned
      - hver celle indeholder min_balance og om planen failer.

    Returnerer en dict der er JSON-venlig til template:
      {
        "ages": [...],
        "net_month": [...],
        "min_balance": [[...], ...],   # [y][x]
        "failed": [[0/1, ...], ...],   # [y][x]
      }
    """
    # 1) Pensionsaldre som hele år
    ages: List[int] = list(range(int(min_retire_age), int(max_retire_age) + 1))

    # 2) Nettoforbrug pr. måned
    net_month_levels: List[int] = list(
        range(int(min_net_month), int(max_net_month) + 1, int(net_step))
    )

    min_balance_matrix: List[List[float]] = []
    fail_matrix: List[List[int]] = []

    # 3) Loop over alle kombinationer
    for net_month in net_month_levels:
        row_min: List[float] = []
        row_fail: List[int] = []

        target_net_year = net_month * 12.0

        for retire_age in ages:
            # vigtig: kopi af konti/pensioner for hver simulering
            accounts = deepcopy(base_capital_accounts)
            pensions = deepcopy(base_pensions)

            res = simulate_plan(
                person=person,
                retirement_age=float(retire_age),
                target_net_withdrawal_per_year=target_net_year,
                capital_accounts=accounts,
                pensions=pensions,
            )
            row_min.append(float(res["min_balance"]))
            row_fail.append(int(res["failed"]))

        min_balance_matrix.append(row_min)
        fail_matrix.append(row_fail)

    return {
        "ages": ages,
        "net_month": net_month_levels,
        "min_balance": min_balance_matrix,
        "failed": fail_matrix,
    }
