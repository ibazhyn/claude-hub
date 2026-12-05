#!/bin/sh
# Secret lint for the coordination board - POSIX shell variant of scripts/secret_lint.py (same rules).
#   sh scripts/secret-lint.sh            checks what `git commit` is about to record (pre-commit hook)
#   sh scripts/secret-lint.sh FILE...    checks files on disk
# Prints file:line: <pattern name>, never the matched value. Exit 0 = clean, 1 = findings.
# Refuses .env* files and text that looks like a credential. Keep in step with secret_lint.py.

B='(^|[^A-Za-z0-9_])'

check_file() {  # $1 = name to report, $2 = file holding the content
  case "$1" in
    .env|.env.*|*/.env|*/.env.*)
      echo "$1:0: .env files never enter this repo"; return ;;
  esac
  report() {  # $1 = pattern name; stdin = grep -n output
    while IFS=: read -r n _rest; do
      [ -n "$n" ] && echo "$name:$n: $1"
    done
  }
  name="$1"
  grep -nE -e '-----BEGIN ([A-Z0-9]+ )*PRIVATE KEY' "$2" | report private-key-block
  grep -nE -e "${B}(gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})" "$2" | report github-token
  grep -nE -e "${B}sk-[A-Za-z0-9_-]{20,}" "$2" | report sk-style-api-key
  grep -nE -e "${B}xox[abposr]-[A-Za-z0-9-]{10,}" "$2" | report slack-token
  grep -nE -e "${B}(AKIA|ASIA)[0-9A-Z]{16}([^A-Za-z0-9_]|$)" "$2" | report aws-access-key-id
  grep -nE -e "[a-zA-Z][a-zA-Z0-9+.-]*://[^[:space:]/:@'\"<>]+:[^[:space:]/@'\"<>]+@" "$2" | report credentials-in-url
  grep -niE -e "[A-Za-z0-9_.-]*(key|token|secret|password|passwd|pwd)[A-Za-z0-9_.-]*[[:space:]]*[:=][[:space:]]*['\"]?[A-Za-z0-9+/_.=-]{20,}" "$2" | report secret-assignment
  grep -niE -e "${B}(token|secret|password|api[_-]?key|private[_-]?key)[^A-Za-z0-9_]{1,4}[A-Za-z0-9+/]{32,}" "$2" | report long-value-near-secret-word
}

tmp="${TMPDIR:-/tmp}/secret-lint.$$"
: > "$tmp.out"
if [ "$#" -gt 0 ]; then
  for f in "$@"; do [ -f "$f" ] && check_file "$f" "$f" >> "$tmp.out"; done
else
  git diff --cached --name-only --diff-filter=ACMR > "$tmp.list" || exit 2
  while IFS= read -r f; do
    [ -n "$f" ] || continue
    git show ":$f" > "$tmp.blob" 2>/dev/null || continue
    check_file "$f" "$tmp.blob" >> "$tmp.out"
  done < "$tmp.list"
  rm -f "$tmp.list" "$tmp.blob"
fi
status=0
if [ -s "$tmp.out" ]; then
  cat "$tmp.out"; status=1
  echo "secret lint: findings above - remove them (name the variable, never its value); nothing was recorded."
fi
rm -f "$tmp.out"
exit "$status"
