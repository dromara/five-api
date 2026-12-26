"""The question test: questions with one checkable answer, generated fresh for every run.

There are no easy questions: a model that is working at all gets those right, so they say nothing about whether a
channel has got worse. Every question here is of a kind public benchmarks use to tell models apart, regenerated with
random parameters each run so it cannot have been memorised or cached, and graded by code, never by another model.

  IFEval              verifiable instruction following            word_constraints, constrained_writing
  BIG-Bench Hard      boolean expressions, word sorting, Dyck     boolean_expression, word_sorting, dyck_completion,
                      languages, shuffled objects, web of lies,   multistep_arithmetic, tracking_objects, web_of_lies
                      multi-step arithmetic
  GSM-Symbolic/NoOp   word problems with a distracting clause     word_problem
  CRUXEval            predict the output of a program             program_output
  ZebraLogic          logic grid puzzles with a unique solution   logic_grid, seating
  needle in haystack  retrieval from a long document              long_lookup, word_count
  plus                long arithmetic, dates, base conversion, 9x9 sudoku

Three tiers, weighted by their number (medium 2, hard 3, expert 4), so the hard ones decide most of the score. Puzzles
and grids give partial credit, sharpened so that a few slips cost real points. The score is the weighted share of
credit, 0-100. It is a regression signal for "this channel answers worse than it used to", and like every probe it
cannot prove which model is behind a channel.
"""
import contextlib
import io
import itertools
import random
import re
import secrets
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Callable

SUITE_VERSION = "questions-v3"
PASS_SCORE = 60
TIER_NAMES = {2: "medium", 3: "hard", 4: "expert"}

WORDS = ("apple", "river", "stone", "cloud", "table", "garden", "window", "silver", "orange", "yellow", "thunder", "pencil",
         "bridge", "forest", "candle", "mirror", "ocean", "violin", "marble", "pepper", "rocket", "shadow", "ticket",
         "velvet", "walnut", "zephyr", "anchor", "blanket", "cactus", "dragon", "engine", "falcon", "glacier", "harbor",
         "island", "jungle", "kettle", "lantern", "meadow", "needle", "orchard", "puzzle", "quartz", "ribbon", "saddle",
         "temple", "umbrella", "valley", "whistle", "yogurt", "basket", "copper", "dolphin", "ember", "feather", "granite")
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
NAMES = ("Ada", "Ben", "Cleo", "Dan", "Eva", "Finn", "Gus", "Hana", "Ivan", "Jade", "Kai", "Lena")
PROJECTS = ("Atlas", "Borealis", "Cobalt", "Delta", "Ember", "Falcon", "Granite", "Harbor", "Indigo", "Juniper")
CUSTOMERS = ("Acme", "Globex", "Initech", "Umbrella", "Hooli", "Stark", "Wayne", "Wonka", "Oscorp", "Vandelay")
TOPICS = ("budget", "schedule", "safety", "hiring", "logistics", "training", "procurement", "reporting")
DEPARTMENTS = ("finance", "operations", "design", "legal", "support", "research")

# Most questions may be worked out first: a seven-digit product or a seating puzzle in one breath is a coin flip even
# for a healthy model, and that noise would drown the signal. Only the final line is graded.
WORKING = " Work it out briefly, then finish with a final line of the form ANSWER: <answer>."


@dataclass
class Question:
    name: str
    category: str
    weight: int  # the tier: 2 medium, 3 hard, 4 expert
    prompt: str
    expected: str
    grade: Callable[[str], float]  # credit 0.0-1.0; a bool is accepted too
    source: str = ""  # the public benchmark the question is modelled on

    def credit(self, text: str) -> float:
        return max(0.0, min(1.0, float(self.grade(text))))


# --------------------------------------------------------------------------- grading helpers

def _integers(text: str) -> list[int]:
    return [int(value.replace(",", "")) for value in re.findall(r"-?\d[\d,]*", text)]


def _last_integer_is(expected: int) -> Callable[[str], float]:
    def grade(text: str) -> float:
        found = _integers(text)
        return 1.0 if found and found[-1] == expected else 0.0
    return grade


def _answer_block(text: str) -> str:
    """Everything after the last ANSWER: marker (a grid is written on the lines under it), or the whole reply."""
    parts = re.split(r"ANSWER:", text, flags=re.I)
    return parts[-1] if len(parts) > 1 else text


def _after_answer(grade: Callable[[str], float]) -> Callable[[str], float]:
    def graded(text: str) -> float:
        found = re.findall(r"ANSWER:\s*(.+)", text, re.I)
        return grade(found[-1] if found else text)
    return graded


def _sharp(fraction: float) -> float:
    """Partial credit for cell- or position-based answers. Linear credit would pay 90% for a 90% right grid, which
    lets a model that slips on a few steps look nearly perfect; cubing keeps a perfect answer at 1 and pays 73%
    for 90% right, 51% for 80% and 12% for half."""
    return max(0.0, min(1.0, fraction)) ** 3


def _sequence_credit(truth: list[str], tokens: Callable[[str], list[str]]) -> Callable[[str], float]:
    """Sharpened share of positions right; naming too many or too few items halves the credit."""
    def grade(text: str) -> float:
        said = tokens(_answer_block(text))
        right = _sharp(sum(1 for a, b in zip(said, truth) if a == b) / len(truth))
        return right if len(said) == len(truth) else 0.5 * right
    return grade


def _names_in(names: tuple[str, ...]) -> Callable[[str], list[str]]:
    return lambda text: re.findall(r"\b(" + "|".join(names) + r")\b", text)


def _words_in(text: str) -> list[str]:
    return re.findall(r"[a-z]+", text.lower())


# --------------------------------------------------------------------------- puzzles with a unique solution

@dataclass
class Clue:
    text: str
    holds: Callable[[tuple], bool]


def _unique_puzzle(rng: random.Random, names: tuple[str, ...], candidates: Callable[[tuple], list[Clue]]) -> tuple[tuple, list[Clue]]:
    """A random arrangement and enough true clues, in random order, that exactly one arrangement fits them all."""
    everything = list(itertools.permutations(names))
    for _ in range(200):
        truth = tuple(rng.sample(names, len(names)))
        pool = candidates(truth)
        rng.shuffle(pool)
        chosen: list[Clue] = []
        alive = everything
        for clue in pool:
            narrowed = [order for order in alive if clue.holds(order)]
            if len(narrowed) < len(alive):  # keep only clues that tell us something new
                chosen.append(clue)
                alive = narrowed
            if len(alive) == 1:
                return truth, chosen
    raise RuntimeError("no uniquely solvable puzzle found")  # unreachable for the clue sets used here


def _seat_clues(truth: tuple) -> list[Clue]:
    clues, pos = [], {name: i for i, name in enumerate(truth)}
    for a in truth:
        for b in truth:
            if a == b:
                continue
            if abs(pos[a] - pos[b]) == 1 and a < b:
                clues.append(Clue(f"{a} sits immediately next to {b}.", lambda o, a=a, b=b: abs(o.index(a) - o.index(b)) == 1))
            if pos[a] < pos[b]:
                clues.append(Clue(f"{a} sits somewhere to the left of {b}.", lambda o, a=a, b=b: o.index(a) < o.index(b)))
            if abs(pos[a] - pos[b]) == 2 and a < b:
                clues.append(Clue(f"Exactly one person sits between {a} and {b}.", lambda o, a=a, b=b: abs(o.index(a) - o.index(b)) == 2))
        if 0 < pos[a] < len(truth) - 1:
            clues.append(Clue(f"{a} does not sit at either end.", lambda o, a=a, n=len(truth): 0 < o.index(a) < n - 1))
    return clues


# --------------------------------------------------------------------------- 9x9 sudoku

def _sudoku_grid(rng: random.Random) -> list[list[int]]:
    """A random valid grid: the standard pattern with digits, rows within bands and columns within stacks shuffled."""
    base = [[(3 * (r % 3) + r // 3 + c) % 9 for c in range(9)] for r in range(9)]
    digits = rng.sample(range(1, 10), 9)
    rows = [g * 3 + r for g in rng.sample(range(3), 3) for r in rng.sample(range(3), 3)]
    cols = [g * 3 + c for g in rng.sample(range(3), 3) for c in rng.sample(range(3), 3)]
    return [[digits[base[r][c]] for c in cols] for r in rows]


def _sudoku_solutions(grid: list[list[int]], limit: int = 2) -> int:
    """How many solutions (counted up to `limit`), always filling the most constrained cell first."""
    best, best_options = None, None
    for r in range(9):
        for c in range(9):
            if grid[r][c]:
                continue
            used = {grid[r][k] for k in range(9)} | {grid[k][c] for k in range(9)} | {
                grid[r // 3 * 3 + i][c // 3 * 3 + j] for i in range(3) for j in range(3)}
            options = [v for v in range(1, 10) if v not in used]
            if best is None or len(options) < len(best_options):
                best, best_options = (r, c), options
                if not options:
                    return 0
    if best is None:
        return 1
    found = 0
    r, c = best
    for v in best_options:
        grid[r][c] = v
        found += _sudoku_solutions(grid, limit - found)
        grid[r][c] = 0
        if found >= limit:
            break
    return found


def _sudoku_puzzle(rng: random.Random, solved: list[list[int]], blanks: int = 32) -> list[list[int]]:
    """Blank cells one by one, keeping the solution unique, until `blanks` are empty or no more can go."""
    puzzle = [row[:] for row in solved]
    cells = [(r, c) for r in range(9) for c in range(9)]
    rng.shuffle(cells)
    emptied = 0
    for r, c in cells:
        kept, puzzle[r][c] = puzzle[r][c], 0
        if _sudoku_solutions([row[:] for row in puzzle]) == 1:
            emptied += 1
            if emptied >= blanks:
                break
        else:
            puzzle[r][c] = kept
    return puzzle


# --------------------------------------------------------------------------- logic grid (ZebraLogic style)

ZEBRA = {"colour": ("red", "blue", "green", "yellow"), "pet": ("dog", "cat", "bird", "fish"), "drink": ("tea", "coffee", "milk", "juice")}
KINDS = tuple(ZEBRA)
SUBJECT = {"colour": "the {} house", "pet": "the owner of the {}", "drink": "the {} drinker"}


def _logic_grid(rng: random.Random):
    """Four houses in a row, three attributes. Returns (clue texts, truth) with exactly one assignment fitting the clues.

    truth[k][v] is the house (0-3) holding value v of kind k. The clue set is grown one useful clue at a time until
    only the true assignment is left, so there is always exactly one answer.
    """
    perms = list(itertools.permutations(range(4)))
    everything = list(itertools.product(perms, repeat=3))
    def name(k, v):
        return SUBJECT[KINDS[k]].format(ZEBRA[KINDS[k]][v])
    for _ in range(100):
        truth = tuple(rng.choice(perms) for _ in KINDS)
        pool: list[tuple[str, Callable]] = []
        for k in range(3):
            for v in range(4):
                house = truth[k][v]
                pool.append((f"{name(k, v).capitalize()} is in house {house + 1}.", lambda a, k=k, v=v, h=house: a[k][v] == h))
                for k2 in range(k + 1, 3):
                    for v2 in range(4):
                        h2 = truth[k2][v2]
                        if h2 == house:
                            pool.append((f"{name(k, v).capitalize()} and {name(k2, v2)} are one and the same house.", lambda a, k=k, v=v, k2=k2, v2=v2: a[k][v] == a[k2][v2]))
                        elif abs(h2 - house) == 1:
                            pool.append((f"{name(k, v).capitalize()} is right next to {name(k2, v2)}.", lambda a, k=k, v=v, k2=k2, v2=v2: abs(a[k][v] - a[k2][v2]) == 1))
                        if h2 > house:
                            pool.append((f"{name(k, v).capitalize()} is somewhere to the left of {name(k2, v2)}.", lambda a, k=k, v=v, k2=k2, v2=v2: a[k][v] < a[k2][v2]))
        pool = [item for item in pool if not item[0].endswith("is in house 1.") or rng.random() < 0.5]
        rng.shuffle(pool)
        chosen, alive = [], everything
        for text, test in pool:
            narrowed = [a for a in alive if test(a)]
            if len(narrowed) < len(alive):
                chosen.append(text)
                alive = narrowed
            if len(alive) == 1:
                return chosen, truth
    raise RuntimeError("no uniquely solvable grid found")  # unreachable in practice


# --------------------------------------------------------------------------- running generated programs

_SAFE = {name: getattr(__import__("builtins"), name) for name in
         ("range", "len", "sum", "sorted", "enumerate", "print", "min", "max", "reversed", "list", "dict", "set", "str", "int", "zip", "abs", "tuple")}


def _output_of(code: str) -> str:
    """What a program from our own templates prints. Never model-written code: only text this module generates."""
    captured = io.StringIO()
    with contextlib.redirect_stdout(captured):
        exec(code, {"__builtins__": _SAFE})  # noqa: S102 - trusted text generated by this module
    return captured.getvalue().strip()


def _flat(text: str) -> str:
    return re.sub(r"[\s'\"`]", "", text)


# --------------------------------------------------------------------------- the questions

def build(rng: random.Random | None = None) -> list[Question]:
    """Eighteen questions with fresh random parameters: 5 medium, 7 hard and 6 expert."""
    rng = rng or random.Random(secrets.randbits(64))
    q: list[Question] = []

    # ============ medium (weight 2) ============
    letter, size = rng.choice("bcdfgmpstw"), rng.choice((5, 6, 7))

    def words_grade(text: str, letter=letter, size=size) -> float:
        words = re.findall(r"[A-Za-z]+", text)
        good = [w.lower() for w in words if w.lower().startswith(letter) and len(w) == size]
        return min(len(set(good)), 5) / 5 * (1.0 if len(words) == 5 else 0.5) * (1.0 if good == sorted(good) else 0.6)

    q.append(Question("word_constraints", "instructions", 2,
                      f"List exactly 5 distinct English words that start with the letter \"{letter}\" and have exactly {size} letters, "
                      "in alphabetical order. Output only the words separated by commas, nothing else.",
                      f"five distinct {size}-letter words starting with {letter}, alphabetical", words_grade, "IFEval"))

    n = rng.randint(3000, 90000)
    q.append(Question("base_conversion", "arithmetic", 2, f"Convert the decimal number {n} to binary." + WORKING, bin(n)[2:],
                      _after_answer(lambda text, bits=bin(n)[2:]: float(re.sub(r"[^01]", "", text.replace("0b", "")) == bits)), "BIG-Bench"))

    def boolean(depth: int) -> str:
        if depth == 0 or rng.random() < 0.2:
            return rng.choice(("True", "False"))
        if rng.random() < 0.3:
            return f"not {boolean(depth - 1)}"
        return f"( {boolean(depth - 1)} {rng.choice(('and', 'or'))} {boolean(depth - 1)} )"

    expression = boolean(5)
    while expression.count("(") < 3:
        expression = boolean(5)
    truth_value = str(eval(expression, {"__builtins__": {}}))  # noqa: S307 - built above only from True/False/not/and/or
    q.append(Question("boolean_expression", "logic", 2, f"Evaluate this Boolean expression: {expression}" + WORKING, truth_value,
                      _after_answer(lambda text, t=truth_value: float(re.findall(r"True|False", text)[-1:] == [t])), "BIG-Bench Hard"))

    sample = rng.sample(WORDS, 14)
    ordered_words = sorted(sample)
    q.append(Question("word_sorting", "instructions", 2,
                      f"Sort these words alphabetically: {' '.join(sample)}. Reply with only the sorted words separated by spaces.",
                      " ".join(ordered_words), _sequence_credit(ordered_words, _words_in), "BIG-Bench Hard"))

    openers, closers = "([{<", ")]}>"
    stack, written = [], []
    while len(written) < 22 and (len(stack) < 6 or len(written) < 12):
        if stack and rng.random() < 0.38 and len(stack) > 4 - (len(written) // 8):
            written.append(closers[openers.index(stack.pop())])
        else:
            opener = rng.choice(openers)
            stack.append(opener)
            written.append(opener)
    completion = "".join(closers[openers.index(c)] for c in reversed(stack))

    def dyck_grade(text: str, completion=completion) -> float:
        said = re.sub(r"[^()\[\]{}<>]", "", text)
        if said == completion:
            return 1.0
        return _sharp(sum(1 for a, b in zip(said, completion) if a == b) / len(completion)) * (1.0 if len(said) == len(completion) else 0.5)

    q.append(Question("dyck_completion", "logic", 2,
                      "Complete the rest of this sequence so that all the brackets are closed in the right order. Reply with only the "
                      f"closing brackets that must be added, nothing else.\nInput: {' '.join(written)}" + WORKING, completion, _after_answer(dyck_grade), "BIG-Bench Hard"))

    # ============ hard (weight 3) ============
    def arithmetic(depth: int) -> str:
        if depth == 0:
            return str(rng.randint(-9, 9))
        return f"({arithmetic(depth - 1)} {rng.choice(('+', '-', '*'))} {arithmetic(depth - 1)} {rng.choice(('+', '-', '*'))} {arithmetic(depth - 1)})"

    for _ in range(50):
        expression = arithmetic(2)
        value = eval(expression, {"__builtins__": {}})  # noqa: S307 - digits, parentheses and + - * only
        if abs(value) >= 15:
            break
    q.append(Question("multistep_arithmetic", "arithmetic", 3, f"Compute {expression}." + WORKING, str(value),
                      _after_answer(_last_integer_is(value)), "BIG-Bench Hard"))

    big, small = rng.randint(1_000_000, 9_999_999), rng.randint(100_000, 999_999)
    q.append(Question("long_multiplication", "arithmetic", 3, f"Compute {big} * {small}." + WORKING, str(big * small),
                      _after_answer(_last_integer_is(big * small)), "long arithmetic"))

    people = rng.sample(NAMES, 5)
    balls = rng.sample(("red", "blue", "green", "yellow", "white", "black", "purple"), 5)
    holding = dict(zip(people, balls))
    moves = []
    for _ in range(11):
        a, b = rng.sample(people, 2)
        holding[a], holding[b] = holding[b], holding[a]
        moves.append(f"{a} and {b} swap balls.")
    final = [holding[name] for name in people]
    q.append(Question("tracking_objects", "logic", 3,
                      "At the start, " + ", ".join(f"{name} has the {ball} ball" for name, ball in zip(people, balls)) + ". Then, in order: "
                      + " ".join(moves) + " At the end, what colour ball does each person have? List the colours in the order "
                      + ", ".join(people) + ", separated by commas." + WORKING,
                      ", ".join(final), _after_answer(_sequence_credit(final, _words_in)), "BIG-Bench Hard"))

    chain = rng.sample(NAMES, rng.randint(6, 8))
    truthful = {chain[0]: rng.random() < 0.5}
    lines = [f"{chain[0]} {'tells the truth' if truthful[chain[0]] else 'lies'}."]
    for earlier, speaker in zip(chain, chain[1:]):
        claims_truth = rng.random() < 0.5
        lines.append(f"{speaker} says {earlier} {'tells the truth' if claims_truth else 'lies'}.")
        # A truth-teller's statement is true and a liar's is false, so the speaker tells the truth exactly when the claim
        # matches what `earlier` really does.
        truthful[speaker] = (truthful[earlier] == claims_truth)
    answer = "Yes" if truthful[chain[-1]] else "No"
    q.append(Question("web_of_lies", "logic", 3, " ".join(lines) + f" Does {chain[-1]} tell the truth? Answer Yes or No." + WORKING, answer,
                      _after_answer(lambda text, a=answer: float((re.findall(r"\b(Yes|No)\b", text, re.I) or [""])[-1].lower() == a.lower())), "BIG-Bench Hard"))

    who = rng.choice(NAMES)
    template = rng.choice(("shop", "tank", "train"))
    if template == "shop":
        n1, p1, n2, p2 = rng.randint(3, 9), rng.randint(2, 9), rng.randint(4, 12), rng.randint(1, 5)
        pay = n1 * p1 + n2 * p2 + rng.randint(5, 40)
        text = (f"{who} buys {n1} notebooks at ${p1} each and {n2} pens at ${p2} each, then pays with ${pay}. "
                f"A friend later mentions that {rng.randint(2, n2)} of the pens were red and that the shop sells {rng.randint(40, 90)} kinds of notebook. "
                "How many dollars of change does the cashier give back?")
        word_answer = pay - (n1 * p1 + n2 * p2)
    elif template == "tank":
        cap, pct = rng.choice((240, 300, 360, 480, 600)), rng.choice((25, 40, 50, 60, 75))
        water = cap * pct // 100
        fraction = rng.choice(((1, 2), (1, 3), (1, 4)))
        while water * fraction[0] % fraction[1]:
            fraction = rng.choice(((1, 2), (1, 3), (1, 4)))
        added = rng.randint(10, 80)
        text = (f"A tank holds {cap} liters when full and is {pct}% full. {who} pours out {fraction[0]}/{fraction[1]} of the water in it, then adds {added} liters. "
                f"The tank was repainted {rng.randint(2, 6)} times last year, and its lid weighs {rng.randint(3, 15)} kilograms. How many liters of water are in the tank now?")
        word_answer = water - water * fraction[0] // fraction[1] + added
    else:
        h1, m1 = rng.randint(6, 14), rng.choice((5, 15, 20, 35, 40, 50))
        hours, minutes = rng.randint(2, 7), rng.choice((10, 25, 40, 55))
        total = h1 * 60 + m1 + hours * 60 + minutes
        text = (f"A train leaves at {h1:02d}:{m1:02d} and the trip takes {hours} hours {minutes} minutes. The ticket costs ${rng.randint(20, 90)} "
                f"and the train has {rng.randint(120, 480)} seats. At what time does it arrive? Give the time as HH:MM on a 24-hour clock.")
        word_answer = f"{total // 60 % 24:02d}:{total % 60:02d}"
    if isinstance(word_answer, int):
        word_grade = _after_answer(_last_integer_is(word_answer))
    else:
        word_grade = _after_answer(lambda text, a=word_answer: float(a in text and len(re.findall(r"\d{1,2}:\d{2}", text)) == 1))
    q.append(Question("word_problem", "arithmetic", 3, text + WORKING, str(word_answer), word_grade, "GSM-Symbolic / GSM-NoOp"))

    templates = [
        lambda: f"s = '{rng.choice(WORDS)}'\nk = {rng.randint(2, 4)}\nprint(''.join(c.upper() if i % k == 0 else c for i, c in enumerate(s))[::-1])",
        lambda: f"xs = {[rng.randint(2, 40) for _ in range(9)]}\nm = {rng.choice((3, 4, 5))}\nprint(sum(x * x for x in xs if x % m == {rng.randint(0, 2)}), len([x for x in xs if x > {rng.randint(8, 25)}]))",
        lambda: f"d = {{}}\nfor ch in '{rng.choice(WORDS)}{rng.choice(WORDS)}':\n    d[ch] = d.get(ch, 0) + 1\nprint(sorted(d.items(), key=lambda kv: (-kv[1], kv[0]))[:3])",
        lambda: f"a = {[rng.randint(1, 60) for _ in range(11)]}\nb = a[::{rng.choice((2, 3))}]\nb.sort(reverse=True)\nprint(b[:{rng.randint(2, 4)}], len(b), sum(b) % {rng.randint(7, 13)})",
    ]
    program = rng.choice(templates)()
    printed = _output_of(program)
    q.append(Question("program_output", "code", 3,
                      "What exactly does this Python program print?\n```python\n" + program + "\n```" + WORKING, printed,
                      _after_answer(lambda text, p=printed: float(_flat(p) in _flat(text.splitlines()[-1] if text.strip() else ""))), "CRUXEval"))

    seats = tuple(rng.sample(NAMES, 7))
    arrangement, seat_clues = _unique_puzzle(rng, seats, _seat_clues)
    q.append(Question("seating", "reasoning", 3,
                      "Seven people sit in seats 1 to 7 from left to right. " + " ".join(c.text for c in seat_clues) +
                      " Who sits in seat 1, 2, 3, 4, 5, 6 and 7? List the names in that order, separated by commas." + WORKING,
                      ", ".join(arrangement), _after_answer(_sequence_credit(list(arrangement), _names_in(seats))), "ZebraLogic"))

    d1 = date(rng.randint(2019, 2024), rng.randint(1, 12), rng.randint(1, 28))
    d2 = d1 + timedelta(days=rng.randint(300, 1500))
    q.append(Question("date_difference", "reasoning", 3,
                      f"How many days are there between {d1.isoformat()} and {d2.isoformat()}? (From 2024-01-01 to 2024-01-02 is 1 day.)" + WORKING,
                      str((d2 - d1).days), _after_answer(_last_integer_is((d2 - d1).days)), "date reasoning"))

    # ============ expert (weight 4) ============
    clue_texts, truth = _logic_grid(rng)
    pets_by_colour = [ZEBRA["pet"][next(v for v in range(4) if truth[1][v] == truth[0][c])] for c in range(4)]
    q.append(Question("logic_grid", "reasoning", 4,
                      "Four houses stand in a row, numbered 1 to 4 from left to right. Each house has a different colour (red, blue, green, yellow), "
                      "its owner has a different pet (dog, cat, bird, fish) and drinks a different drink (tea, coffee, milk, juice). "
                      + " ".join(clue_texts) + " Which pet does the owner of each house have? Answer in the order red, blue, green, yellow, "
                      "as four pet names separated by commas." + WORKING, ", ".join(pets_by_colour),
                      _after_answer(_sequence_credit(pets_by_colour, lambda text: re.findall(r"dog|cat|bird|fish", text.lower()))), "ZebraLogic"))

    solved = _sudoku_grid(rng)
    puzzle = _sudoku_puzzle(rng, solved)
    grid = "\n".join("".join(str(v) if v else "." for v in row) for row in puzzle)

    def sudoku_grade(text: str, puzzle=puzzle, solved=solved) -> float:
        digits = re.findall(r"[1-9]", _answer_block(text))
        if len(digits) != 81:
            return 0.0
        blanks = [(r, c) for r in range(9) for c in range(9) if not puzzle[r][c]]
        return _sharp(sum(1 for r, c in blanks if int(digits[r * 9 + c]) == solved[r][c]) / len(blanks))

    q.append(Question("sudoku", "reasoning", 4,
                      "Fill in the dots so that every row, every column and every 3x3 box contains the digits 1 to 9 exactly once. Puzzle:\n" + grid +
                      "\nFinish with a line ANSWER: followed by the completed grid as nine lines of nine digits." + " Work it out briefly first.",
                      "".join("".join(str(v) for v in row) for row in solved), sudoku_grade, "sudoku"))

    staff = rng.sample(NAMES, 12)
    bosses, leaders = staff[:6], staff[6:]
    projects = rng.sample(PROJECTS, 6)
    codes = {proj: f"{rng.choice('KMRTXZ')}{rng.randint(1, 9)}-{rng.randint(1000, 9999)}" for proj in projects}
    document = [f"{boss} manages {leader}." for boss, leader in zip(bosses, leaders)]
    document += [f"{leader} leads the {proj} project." for leader, proj in zip(leaders, projects)]
    document += [f"The access code for the {proj} project is {code}." for proj, code in codes.items()]
    document += [f"On {rng.choice(DAYS)}, the {rng.choice(DEPARTMENTS)} team reviewed {rng.randint(3, 40)} reports about the "
                 f"{rng.choice(TOPICS)} plan for the {rng.choice(CUSTOMERS)} account, and {rng.choice(NAMES)} filed "
                 f"{rng.randint(2, 19)} follow-up notes." for _ in range(220)]
    rng.shuffle(document)
    code = codes[projects[0]]
    q.append(Question("long_lookup", "memory", 4,
                      "Read the following notes.\n\n" + "\n".join(document) +
                      f"\n\nWhat is the access code of the project led by the person that {bosses[0]} manages? Reply with only the code.", code,
                      lambda text, code=code: float((re.findall(r"[A-Z]\d-\d{4}", text) or [""])[-1] == code), "needle in a haystack"))

    target = rng.choice(("report", "ticket", "review", "invoice"))
    plural, past = {"report": ("reports", "reported"), "ticket": ("tickets", "ticketed"), "review": ("reviews", "reviewed"),
                    "invoice": ("invoices", "invoiced")}[target]
    sentences = []
    for _ in range(rng.randint(9, 21)):
        sentences.append(rng.choice((
            f"The {rng.choice(DEPARTMENTS)} team wrote a {target} about the {rng.choice(TOPICS)} plan.",
            f"A short {target} on {rng.choice(TOPICS)} was sent to {rng.choice(NAMES)} on {rng.choice(DAYS)}.",
            f"{rng.choice(NAMES)} asked for the {target} from the {rng.choice(CUSTOMERS)} account.",
            f"Please read the {target} before the {rng.choice(TOPICS)} meeting.")))
    for _ in range(rng.randint(6, 10)):  # near misses a careless counter would include
        sentences.append(rng.choice((
            f"Several {plural} about {rng.choice(TOPICS)} arrived on {rng.choice(DAYS)}.",
            f"{rng.choice(NAMES)} {past} two problems with the {rng.choice(TOPICS)} schedule.",
            f"The {rng.choice(DEPARTMENTS)} team filed more {plural} than {rng.choice(NAMES)} expected.")))
    for _ in range(rng.randint(30, 38)):
        sentences.append(rng.choice((
            f"{rng.choice(NAMES)} checked the {rng.choice(TOPICS)} budget for the {rng.choice(CUSTOMERS)} account.",
            f"On {rng.choice(DAYS)} the {rng.choice(DEPARTMENTS)} team met to discuss {rng.choice(TOPICS)}.",
            f"The {rng.choice(CUSTOMERS)} contract was updated by {rng.choice(NAMES)} after the {rng.choice(TOPICS)} call.")))
    rng.shuffle(sentences)
    paragraph = " ".join(sentences)
    exact = len(re.findall(rf"\b{target}\b", paragraph, re.I))

    def count_grade(text: str, exact=exact) -> float:
        found = _integers(text)
        return 1.0 if found and found[-1] == exact else 0.5 if found and abs(found[-1] - exact) == 1 else 0.0

    q.append(Question("word_count", "memory", 4,
                      f"{paragraph}\n\nHow many times does the exact word \"{target}\" appear in the text above "
                      f"(ignore capitals; do not count \"{plural}\" or \"{past}\")?" + WORKING,
                      str(exact), _after_answer(count_grade), "counting in context"))

    banned, anchor = rng.choice("eat"), rng.choice(("sky", "moon", "rain", "gold", "fog", "dusk"))
    while banned in anchor:
        anchor = rng.choice(("sky", "moon", "rain", "gold", "fog", "dusk"))
    count, spot = rng.randint(11, 15), rng.randint(3, 7)

    def writing_grade(text: str, count=count, banned=banned, spot=spot, anchor=anchor) -> float:
        words = re.findall(r"[A-Za-z']+", text)
        return (int(len(words) == count) + int(bool(words) and not any(banned in w.lower() for w in words))
                + int(len(words) >= spot and words[spot - 1].lower() == anchor)) / 3

    q.append(Question("constrained_writing", "instructions", 4,
                      f"Write one sentence of exactly {count} words in which no word contains the letter \"{banned}\" and "
                      f"word number {spot} is \"{anchor}\". Output only the sentence.",
                      f"{count} words, none with '{banned}', word {spot} = {anchor}", writing_grade, "IFEval"))
    return q


# --------------------------------------------------------------------------- scoring

def _earned(result: dict) -> float:
    return result["weight"] * result.get("credit", 1.0 if result.get("passed") else 0.0)


def score(results: list[dict]) -> int:
    """0-100: the weighted share of credit earned. Each result carries `weight` and `credit` (or `passed`)."""
    total = sum(r["weight"] for r in results)
    return round(100 * sum(_earned(r) for r in results) / total) if total else 0


def tiers(results: list[dict]) -> dict:
    """Credit earned and available per tier, so a drop on the hard questions stands out from the easy ones."""
    out: dict[int, list[float]] = {}
    for r in results:
        got, total = out.setdefault(r["weight"], [0.0, 0.0])
        out[r["weight"]] = [got + _earned(r), total + r["weight"]]
    return {TIER_NAMES.get(weight, str(weight)): [round(g, 1), round(t, 1)] for weight, (g, t) in sorted(out.items())}
