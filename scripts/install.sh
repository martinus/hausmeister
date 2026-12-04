#!/usr/bin/env bash
# Installs hausmeister, as yourself and not as root:
#
#   curl -fsSL https://raw.githubusercontent.com/martinus/hausmeister/main/scripts/install.sh | bash
#
# It clones hausmeister to ~/.local/share/hausmeister, checks out the newest
# v* tag, and links ~/.local/bin/hausmeister to it. A clone that is already
# there stays as it is: the self-update keeps it new. Running it again only
# fixes the link.
set -euo pipefail

fail() {
    echo "hausmeister install: $*" >&2
    exit 1
}

# All in a function, so that a download that breaks off runs nothing. Each git
# gets stdin from /dev/null: with curl | bash, stdin is the rest of this script.
main() {
    local url=${HAUSMEISTER_URL:-https://github.com/martinus/hausmeister}
    local dir=$HOME/.local/share/hausmeister
    local bin=$HOME/.local/bin
    local tag

    [[ $EUID -ne 0 ]] || fail "Run this as yourself, not as root. hausmeister asks for sudo when it needs it."
    command -v git >/dev/null || fail "hausmeister needs git. Install it first."
    python3 -c 'import sys; sys.exit(sys.version_info < (3, 12))' </dev/null 2>/dev/null ||
        fail "hausmeister needs Python 3.12 or newer as python3."

    if [[ -e $dir ]]; then
        git -C "$dir" rev-parse --git-dir </dev/null >/dev/null 2>&1 || fail "$dir is there, but it is not a git clone."
        echo "Kept the clone in $dir."
    else
        git clone --quiet "$url" "$dir" </dev/null
        tag=$(git -C "$dir" for-each-ref --sort=-v:refname --count=1 --format='%(refname:short)' 'refs/tags/v*')
        [[ -n $tag ]] || fail "$url has no v* tag."
        git -C "$dir" checkout --quiet --detach "$tag" </dev/null
        echo "Installed hausmeister $tag in $dir."
    fi

    [[ ! -e $bin/hausmeister || -L $bin/hausmeister ]] ||
        fail "$bin/hausmeister is there, but it is not a link. Remove it, then run this again."
    mkdir -p "$bin"
    ln -sfn "$dir/hausmeister.py" "$bin/hausmeister"
    echo "Linked $bin/hausmeister."

    case ":$PATH:" in
    *":$bin:"*) echo "Now run: hausmeister update" ;;
    *) echo "$bin is not in your PATH. Add it, or run: $bin/hausmeister update" ;;
    esac
}

main "$@"
