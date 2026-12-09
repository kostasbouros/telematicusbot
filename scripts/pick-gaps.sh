#!/usr/bin/env bash
# Wizard: choose which gaps from reports/Chatbot feature gap analysis.md Claude should work on.
# Reads docs/gap-prompts/*.md, writes the chosen prompts to docs/gap-prompts/SELECTED.md.
# No network, no secrets, no writes outside docs/gap-prompts/.
set -u

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../docs/gap-prompts" && pwd)"
OUT="$DIR/SELECTED.md"
TOTAL_STAGES=4
N=0

stage() { N=$((N + 1)); printf '\n=== Stage %d of %d: %s ===\n\n' "$N" "$TOTAL_STAGES" "$1"; }
field() { sed -n "s/^$2: //p" "$1" | head -n 1; }
fail()  { printf 'Error: %s\n' "$1" >&2; exit 1; }

shopt -s nullglob
ALL=("$DIR"/[AC][0-9][0-9]-*.md)
[ "${#ALL[@]}" -gt 0 ] || fail "no prompt files in $DIR"

# ---------------------------------------------------------------- Stage 1
stage "Which side?"
echo "  1) customer chatbot (C01-C13)"
echo "  2) admin portal     (A01-A09)"
echo "  3) both"
printf 'Choose 1, 2 or 3 [3]: '
read -r side || side=""
case "${side:-3}" in
  1) PREFIX="C" ;;
  2) PREFIX="A" ;;
  3) PREFIX="" ;;
  *) fail "choose 1, 2 or 3" ;;
esac

# ---------------------------------------------------------------- Stage 2
stage "Pick the gaps"
LIST=()
for f in "${ALL[@]}"; do
  base="$(basename "$f")"
  id="${base%%-*}"
  [ -z "$PREFIX" ] || [ "${id:0:1}" = "$PREFIX" ] || continue
  LIST+=("$f")
  printf '  %-4s rank %-2s effort %-4s %-8s %s\n' "$id" "$(field "$f" Rank)" "$(field "$f" Effort)" \
    "$(field "$f" Ratings | cut -d' ' -f1)" "$(field "$f" Title)"
done
echo
echo "Enter ids separated by spaces (for example: C03 A01 A02),"
echo "'quick' for every gap with effort S, or 'all'."
printf 'Your choice: '
read -r choice || choice=""
[ -n "$choice" ] || fail "nothing selected"

SEL=()
for f in "${LIST[@]}"; do
  base="$(basename "$f")"
  id="${base%%-*}"
  pick=0
  for tok in $choice; do
    case "${tok^^}" in
      ALL) pick=1 ;;
      QUICK) [ "$(field "$f" Effort)" = "S" ] && pick=1 ;;
      "$id") pick=1 ;;
    esac
  done
  [ "$pick" -eq 1 ] && SEL+=("$f")
done

# every typed id must exist in the list shown
for tok in $choice; do
  case "${tok^^}" in ALL|QUICK) continue ;; esac
  found=0
  for f in "${LIST[@]}"; do
    base="$(basename "$f")"
    [ "${base%%-*}" = "${tok^^}" ] && found=1
  done
  [ "$found" -eq 1 ] || fail "unknown id: $tok"
done
[ "${#SEL[@]}" -gt 0 ] || fail "nothing matched your choice"

# ---------------------------------------------------------------- Stage 3
stage "Confirm"
IDS=" "
for f in "${SEL[@]}"; do
  base="$(basename "$f")"
  IDS="$IDS${base%%-*} "
  printf '  %-4s effort %-4s %s\n' "${base%%-*}" "$(field "$f" Effort)" "$(field "$f" Title)"
done
echo
case "$IDS" in *" C02 "*) case "$IDS" in *" A05 "*) ;; *) echo "Note: C02 (live takeover) is built together with A05 (staff inbox); consider adding A05." ;; esac ;; esac
case "$IDS" in *" A05 "*) case "$IDS" in *" C02 "*) ;; *) echo "Note: A05 (staff inbox) is built together with C02; consider adding C02." ;; esac ;; esac
case "$IDS" in *" A05 "*|*" A02 "*|*" A09 "*) case "$IDS" in *" A01 "*) ;; *) echo "Note: A02, A05 and A09 build on A01 (ticket workflow); do A01 first." ;; esac ;; esac
case "$IDS" in *" C01 "*) echo "Note: C01 needs your answer on whether the 3Dtracking platform has a device-status API." ;; esac
printf 'Write %d prompt(s) to docs/gap-prompts/SELECTED.md? [y/N] ' "${#SEL[@]}"
read -r yn || yn=""
case "$yn" in y|Y|yes|YES) ;; *) echo "Cancelled, nothing written."; exit 0 ;; esac

# ---------------------------------------------------------------- Stage 4
stage "Write the prompts"
{
  echo "Work through the following ${#SEL[@]} gap(s) one at a time, in this order. For each one: plan first, wait for my approval, implement, test, then stop and summarise before starting the next. Do not commit or push unless I ask."
  for f in "${SEL[@]}"; do
    base="$(basename "$f")"
    echo
    echo "-----"
    echo
    # print only the fenced prompt block
    awk '/^```text$/{on=1; next} /^```$/{if(on){exit}} on{print}' "$f"
  done
} > "$OUT"

COPIED="no"
if command -v clip >/dev/null 2>&1; then clip < "$OUT" && COPIED="yes"
elif command -v pbcopy >/dev/null 2>&1; then pbcopy < "$OUT" && COPIED="yes"
elif command -v xclip >/dev/null 2>&1; then xclip -selection clipboard < "$OUT" && COPIED="yes"
fi

echo "Wrote $OUT"
[ "$COPIED" = "yes" ] && echo "Copied to the clipboard." || echo "No clipboard tool found; open the file and copy it."
echo "Now paste it into Claude."
