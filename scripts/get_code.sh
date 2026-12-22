#!/bin/bash
# Used by update.sh: downloads branch $1 into folder $2. Signed in to GitHub (gh auth login) it also works
# while the repository is private; without a sign-in it works only while the repository is public.
REPO="AntonyNRM/Stock"
GH="$(command -v gh || ls /opt/homebrew/bin/gh /usr/local/bin/gh 2>/dev/null | head -1)"
if [ -n "$GH" ] && "$GH" api "repos/$REPO/tarball/$1" 2>/dev/null | tar xz --strip-components=1 -C "$2" 2>/dev/null \
   && [ -f "$2/trader/__init__.py" ]; then exit 0; fi
if curl -sfL "https://codeload.github.com/$REPO/tar.gz/refs/heads/$1" | tar xz --strip-components=1 -C "$2" 2>/dev/null \
   && [ -f "$2/trader/__init__.py" ]; then exit 0; fi
echo "The repository is private, or there is no internet. Sign in once with:  gh auth login   (get gh: https://cli.github.com)"
exit 0      # update.sh sees that nothing arrived and stops without changing anything
