"""Ways to answer an approval request. Each returns (approved, reason)."""
import sys


def ask(title, detail):
    if not sys.stdin.isatty():
        return False, "no person was available to approve this"
    # Escape control characters so a diff can't redraw the terminal and hide itself.
    safe = "".join(c if c.isprintable() or c in "\n\t" else repr(c)[1:-1] for c in detail)
    print(f"\n--- APPROVAL: {title} ---\n{safe}\n---")
    answer = input("Type y to approve, or say why not: ").strip()
    return answer.lower() in ("y", "yes"), answer


def allow_all(title, detail):
    """Only for evals, which work on throwaway copies."""
    return True, ""
