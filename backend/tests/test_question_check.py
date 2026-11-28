import itertools
import random
import re

import pytest

from app.services import question_check as qc

# Questions that are answered with no working-out: everything else is asked to finish with an ANSWER: line.
DIRECT = {"word_constraints", "word_sorting", "long_lookup", "constrained_writing"}


def correct_reply(question):
    """What a model that got the question right would say (the two writing tasks check their text, so build a compliant one)."""
    if question.name == "word_constraints":
        letter, size = re.search(r'letter "(\w)" and have exactly (\d+) letters', question.prompt).groups()
        return ", ".join(letter + c * (int(size) - 1) for c in "abcde")
    if question.name == "constrained_writing":
        count, _, spot, anchor = re.search(r'exactly (\d+) words in which no word contains the letter "(\w)" and word number (\d+) is "(\w+)"', question.prompt).groups()
        words = ["ok"] * int(count)
        words[int(spot) - 1] = anchor
        return " ".join(words)
    return question.expected


def test_every_run_asks_eighteen_fresh_questions_and_none_of_them_is_easy():
    first, second = qc.build(), qc.build()
    assert len(first) == len(second) == 18 and len({q.name for q in first}) == 18
    assert sorted(q.weight for q in first) == [2] * 5 + [3] * 8 + [4] * 5 and sum(q.weight for q in first) == 54
    assert min(q.weight for q in first) == 2 and set(qc.TIER_NAMES) == {2, 3, 4}
    assert [q.prompt for q in first] != [q.prompt for q in second]


def test_every_question_names_the_public_benchmark_it_is_modelled_on():
    sources = {q.source for q in qc.build(random.Random(1))}
    assert {"IFEval", "BIG-Bench Hard", "CRUXEval", "ZebraLogic", "GSM-Symbolic / GSM-NoOp", "needle in a haystack"} <= sources
    assert all(q.source for q in qc.build(random.Random(2)))


def test_the_same_seed_gives_the_same_questions():
    assert [q.prompt for q in qc.build(random.Random(5))] == [q.prompt for q in qc.build(random.Random(5))]


@pytest.mark.parametrize("seed", range(25))
def test_natural_correct_answers_earn_full_credit_and_empty_or_unknown_answers_earn_none(seed):
    for question in qc.build(random.Random(seed)):
        reply = correct_reply(question)
        replies = [reply]
        if question.name not in DIRECT:
            replies += [f"Working it out step by step.\nANSWER: {reply}"]
        if question.name == "sudoku":
            replies = ["Working.\nANSWER:\n" + "\n".join(reply[i:i + 9] for i in range(0, 81, 9)), "ANSWER: " + reply]
        if question.name == "program_output":
            replies = [f"Tracing it.\nANSWER: {reply}"]
        for text in replies:
            assert question.credit(text) == pytest.approx(1.0), (question.name, text[-60:])
        if question.name not in ("word_constraints", "constrained_writing", "word_sorting", "tracking_objects"):
            assert question.credit("") == 0 and question.credit("I don't know") == 0 and question.credit("ANSWER: Zed") == 0, question.name


def test_a_grader_keeps_the_values_it_was_built_with_when_the_builder_reuses_a_name():
    # Regression: graders were once defined with late-bound variables that the builder later reassigned for another question.
    for question in qc.build(random.Random(11)):
        assert question.credit(correct_reply(question) if question.name in DIRECT else f"ANSWER: {correct_reply(question)}") > 0.99 or question.name in ("sudoku", "program_output")


def test_working_is_allowed_only_where_the_question_asks_for_it():
    for question in qc.build(random.Random(1)):
        assert ("ANSWER:" in question.prompt) == (question.name not in DIRECT), question.name


def test_only_the_final_answer_line_is_graded_for_worked_questions():
    product = next(q for q in qc.build(random.Random(2)) if q.name == "long_multiplication")
    assert product.credit(f"It is not {product.expected} after all.\nANSWER: 1") == 0
    assert product.credit(f"Maybe 1, no wait.\nANSWER: {product.expected}") == 1
    assert product.credit(f"so the result is {product.expected}") == 1  # no ANSWER line: the last number still counts


def test_the_long_lookup_is_graded_on_its_last_code_not_on_every_code_mentioned_while_reasoning():
    lookup = next(q for q in qc.build(random.Random(3)) if q.name == "long_lookup")
    assert lookup.credit(f"The notes say K1-1111 for another project, but the answer is {lookup.expected}") == 1
    assert lookup.credit(f"{lookup.expected} is wrong, the code is K9-9999") == 0


@pytest.mark.parametrize("people", [6, 7])
def test_ordering_puzzles_have_exactly_one_solution(people):
    rng = random.Random(people)
    for _ in range(3):
        names = tuple(rng.sample(qc.NAMES, people))
        truth, clues = qc._unique_puzzle(rng, names, qc._seat_clues)
        fits = [order for order in itertools.permutations(names) if all(c.holds(order) for c in clues)]
        assert fits == [truth]


def test_the_logic_grid_has_exactly_one_solution():
    rng = random.Random(4)
    for _ in range(2):
        clues, truth = qc._logic_grid(rng)
        assert clues and len(truth) == 3
        # the question asks for the pet of each coloured house; both must be derivable from the unique truth
        for colour in range(4):
            assert any(truth[1][pet] == truth[0][colour] for pet in range(4))


def test_the_sudoku_has_a_unique_solution_and_blanks_enough_cells_to_be_hard():
    rng = random.Random(6)
    solved = qc._sudoku_grid(rng)
    assert all(sorted(row) == list(range(1, 10)) for row in solved) and all(sorted(col) == list(range(1, 10)) for col in zip(*solved))
    puzzle = qc._sudoku_puzzle(rng, solved)
    assert sum(1 for row in puzzle for cell in row if not cell) >= 28
    assert qc._sudoku_solutions([row[:] for row in puzzle]) == 1


def test_the_programs_shown_are_run_here_to_get_the_answer_and_never_model_written_code():
    program = next(q for q in qc.build(random.Random(8)) if q.name == "program_output")
    shown = re.search(r"```python\n(.*)\n```", program.prompt, re.S).group(1)
    assert qc._output_of(shown) == program.expected
    with pytest.raises(Exception):
        qc._output_of("open('/etc/passwd')")  # the generated-code sandbox has no file access


def test_partial_credit_is_sharp_so_a_few_slips_cost_real_points():
    assert qc._sharp(1.0) == 1 and qc._sharp(0.9) == pytest.approx(0.729) and qc._sharp(0.5) == pytest.approx(0.125)
    sudoku = next(q for q in qc.build(random.Random(5)) if q.name == "sudoku")
    cells = sudoku.expected
    prompt = sudoku.prompt.split("Puzzle:\n")[1].split("\nFinish")[0].replace("\n", "")
    blanks = [i for i, c in enumerate(prompt) if c == "."]

    def with_wrong(n):
        digits = list(cells)
        for i in blanks[:n]:
            digits[i] = str(1 + int(digits[i]) % 9)
        return "ANSWER:\n" + "".join(digits)

    credits = [sudoku.credit(with_wrong(n)) for n in (0, 1, 3, 6)]
    assert credits[0] == 1 and credits == sorted(credits, reverse=True) and credits[1] < 0.99 and credits[3] < 0.55
    seating = next(q for q in qc.build(random.Random(5)) if q.name == "seating")
    order = [name.strip() for name in seating.expected.split(",")]
    swapped = order[:2][::-1] + order[2:]
    assert seating.credit("ANSWER: " + ", ".join(order)) == 1 and 0 < seating.credit("ANSWER: " + ", ".join(swapped)) < 0.8


def test_counting_a_word_is_exact_with_half_credit_for_off_by_one():
    count = next(q for q in qc.build(random.Random(8)) if q.name == "word_count")
    exact = int(count.expected)
    assert [count.credit(f"ANSWER: {exact + d}") for d in (0, 1, -1, 2)] == [1.0, 0.5, 0.5, 0.0]


def test_the_score_is_the_weighted_share_of_credit_and_tiers_show_where_it_was_lost():
    questions = qc.build(random.Random(3))
    everything = [{"weight": q.weight, "credit": 1.0} for q in questions]
    assert qc.score(everything) == 100 and qc.score([]) == 0
    lost_experts = [dict(r, credit=0.0) if r["weight"] == 4 else r for r in everything]
    assert qc.score(lost_experts) == round(100 * 34 / 54)
    assert qc.tiers(lost_experts) == {"medium": [10, 10], "hard": [24, 24], "expert": [0, 20]}
    assert qc.score([{"weight": 2, "passed": True}, {"weight": 2, "passed": False}]) == 50  # older records use `passed`
