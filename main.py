from pension_models import (
    PersonConfig,
    CapitalAccount,
    DefinedBenefitPension,
    estimate_itp2_annual_pension_at_65,
    estimate_itpk_future_capital,
)
from simulator import (
    max_sustainable_net_withdrawal,
    earliest_retirement_age,
)


def build_example_setup():
    person = PersonConfig(
        current_age=51,
        horizon_age=95,
        income_tax_rate=0.30,        # grov effektiv skat
        work_gross_income=1_630_000, # årlig løn (SEK)
        itp2_years_in_plan=20,       # fx 20 år i ITP2 ved 65
        itp2_has_full_30_years=False
    )

    # Estimér ITP2 ved 65, givet slutløn ~ nuværende løn (forenklet)
    itp2_annual_65 = estimate_itp2_annual_pension_at_65(
        slutlon_arlig=person.work_gross_income,
        years_in_itp2_at_65=person.itp2_years_in_plan
    )

    itp2 = DefinedBenefitPension(
        name="ITP2",
        annual_amount_at_start=itp2_annual_65,
        start_age=65.0,
        end_age=120.0,
        indexation=0.0
    )

    # Offentlig pension – her skriver du dit forventede årsbeløb ved 65
    offentlig = DefinedBenefitPension(
        name="Allmän pension",
        annual_amount_at_start=180_000,
        start_age=65.0,
        end_age=120.0,
        indexation=0.0
    )

    # Frie midler/ISK
    isk = CapitalAccount(
        name="ISK/aktier",
        balance_now=2_000_000,
        annual_return=0.04,
        annual_contribution=0.0,
        contrib_stop_age=55.0,
        tax_on_withdrawal=0.0,
        priority=1
    )

    # Privat pension
    privat_pension = CapitalAccount(
        name="Privat pension",
        balance_now=2_370_000,
        annual_return=0.04,
        annual_contribution=0.0,
        contrib_stop_age=65.0,
        tax_on_withdrawal=0.30,
        priority=0
    )

    # ITPK som kapital
    itpk_capital = estimate_itpk_future_capital(
        current_age=person.current_age,
        retire_age=65.0,
        current_salary=person.work_gross_income,
        annual_salary_growth=0.02,
        annual_return=0.04,
        contribution_rate=0.02
    )

    itpk = CapitalAccount(
        name="ITPK",
        balance_now=itpk_capital,
        annual_return=0.04,
        annual_contribution=0.0,
        contrib_stop_age=65.0,
        tax_on_withdrawal=0.30,
        priority=0
    )

    capital_accounts = [isk, privat_pension, itpk]
    pensions = [itp2, offentlig]

    return person, capital_accounts, pensions


def main():
    print("=== Retirement calculator starter ===")
    person, capital_accounts, pensions = build_example_setup()

    # 1) Hvor meget kan jeg tage ud netto om året, hvis jeg stopper ved 60?
    retire_age = 60.0
    max_net = max_sustainable_net_withdrawal(
        person,
        retirement_age=retire_age,
        capital_accounts=capital_accounts,
        pensions=pensions,
        lower_guess=0.0,
        upper_guess=1_000_000.0,
        tolerance=500.0
    )
    print(f"Maks nettoforbrug pr. år ved pension {retire_age}: ca. {max_net:,.0f} SEK")

    # 2) Hvis jeg vil have fx 50.000 netto om måneden, hvor tidligt kan jeg stoppe?
    target_net_year = 50_000 * 12
    earliest = earliest_retirement_age(
        person,
        target_net_withdrawal_per_year=target_net_year,
        capital_accounts=capital_accounts,
        pensions=pensions,
        min_age=55.0,
        max_age=67.0,
        step=0.5
    )
    print(f"Tidligste retire-alder for 50.000 netto/mnd: {earliest}")


if __name__ == "__main__":
    main()
