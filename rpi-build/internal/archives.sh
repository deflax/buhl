# Cache by the full URL, including its query string, not by a display name.
# Verify the working copy before using it or publishing it to the cache.
cache_archive() {
  local dir=$1 url=$2 refresh=$3 expected=$4 work=$5 label=$6 suffix=$7 digest cached tmp download=0
  shift 7
  mkdir -p -- "$dir" || return 1
  digest=$(printf '%s' "$url" | sha256sum) || return 1
  cached="$dir/${digest%% *}.$suffix"
  if [[ $refresh == 1 || ! -f $cached ]]; then
    download=1
    echo "Downloading $label: $cached" >&2
    curl --globoff -fL "$@" --output "$work" -- "$url" || return 1
  else
    cp -- "$cached" "$work" || return 1
  fi
  digest=$(sha256sum < "$work") || return 1
  if [[ ${digest%% *} != "${expected,,}" ]]; then
    echo "ERROR: $label archive SHA-256 mismatch; check the digest or use --refresh" >&2
    return 1
  fi
  if ((download)); then
    tmp=$(mktemp -- "$cached.part.XXXXXXXX") || return 1
    if ! cp -- "$work" "$tmp" || ! mv -fT -- "$tmp" "$cached"; then
      rm -f -- "$tmp"
      return 1
    fi
  fi
}

stage_ttyd() {
  local cache="$1/ttyd" refresh=$2 dest=$3
  cache_archive "$cache" https://github.com/tsl0922/ttyd/releases/download/1.7.7/ttyd.aarch64 \
    "$refresh" b38acadd89d1d396a0f5649aa52c539edbad07f4bc7348b27b4f4b7219dd4165 \
    "$dest/ttyd.aarch64" ttyd bin --retry 6 --retry-delay 2 --retry-all-errors &&
  cache_archive "$cache" https://raw.githubusercontent.com/tsl0922/ttyd/40e79c706be14029b391f369bee6613c31667abb/LICENSE \
    "$refresh" 8b7e100f8311cb428c57609164d93099bada2599f948359045d1ac876a7a625b \
    "$dest/ttyd.LICENSE" "ttyd license" txt --retry 6 --retry-delay 2 --retry-all-errors
}
