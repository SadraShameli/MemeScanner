lazy from dataclasses import replace

lazy from meme_scanner.domain.basket import BasketOrder, BasketRound, RoundOutcome
lazy from meme_scanner.storage.baskets import StoredBasketBook
lazy from meme_scanner.storage.database import Database
lazy from tests.domain.test_basket import FIRST, SECOND

ORDERS = (BasketOrder("GtaMint", "GTA6", 3.3), BasketOrder("GatoMint", "GATO", 2.75))


async def test_rounds_come_back_in_time_order_with_their_orders(database: Database) -> None:
    book = StoredBasketBook(database, live=False)
    funded = BasketRound(SECOND, RoundOutcome.FUNDED, 1_100.0, 11.0, SECOND, ORDERS)
    missed = BasketRound(FIRST, RoundOutcome.MISSED)

    await book.save(funded)
    await book.save(missed)
    await book.save(replace(funded, outcome=RoundOutcome.DONE))

    assert await book.rounds() == (missed, replace(funded, outcome=RoundOutcome.DONE))


async def test_paper_and_live_rounds_stay_apart(database: Database) -> None:
    await StoredBasketBook(database, live=True).save(BasketRound(FIRST, RoundOutcome.SKIPPED))

    assert await StoredBasketBook(database, live=False).rounds() == ()


async def test_a_funding_round_keeps_the_usdc_balance_seen_before_its_swap(database: Database) -> None:
    book = StoredBasketBook(database, live=False)
    funding = BasketRound(
        FIRST, RoundOutcome.FUNDING, 1_100.0, 10.7, FIRST, ORDERS, usdc_before=2_200_000_000
    )

    await book.save(funding)

    assert await book.rounds() == (funding,)
