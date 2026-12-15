#!/usr/bin/env bash
# Create the RAM disk used by the arena work directory.
#
# The arena writes every RST/TRN of every turn.  Keeping that in /dev/shm
# saves the SSD, but a plain tmpfs may still page under memory pressure.
# Linux 6.4+ has the tmpfs "noswap" option, which guarantees the pages never
# reach the swap file.  The option is fixed at mount time, so this script
# mounts a dedicated filesystem instead of touching the system /dev/shm.
#
# Usage:
#     sudo scripts/setup_vgap_ram.sh
#     sudo VGAP_RAM_SIZE=6G scripts/setup_vgap_ram.sh
#
# The script is idempotent: it keeps an existing noswap mount, refuses to
# remount a mount made without noswap, and appends the fstab entry once.
set -euo pipefail

target="${VGAP_RAM_TARGET:-/mnt/vgap-arena-ram}"
size="${VGAP_RAM_SIZE:-4G}"
user="${SUDO_USER:-${USER}}"
uid="$(id -u "$user")"
gid="$(id -g "$user")"

if [[ "${EUID}" -ne 0 ]]; then
    exec sudo --preserve-env=VGAP_RAM_SIZE,VGAP_RAM_TARGET,SUDO_ASKPASS \
        "$0" "$@"
fi

mount_options() {
    findmnt -no OPTIONS --target "$1" 2>/dev/null | tr ',' '\n'
}

mkdir -p "$target"

# ``findmnt --target`` reports the mount that *contains* the path, so an
# empty directory on the root filesystem would look "mounted" (as ext4).
# Compare the reported mount point with the target itself instead.
if [[ "$(findmnt -no TARGET --target "$target" 2>/dev/null || true)" == "$target" ]]; then
    echo "already mounted: $(findmnt -no SOURCE,FSTYPE,OPTIONS --target "$target")"
    if ! mount_options "$target" | grep -qx noswap; then
        cat >&2 <<EOF
$target is mounted without noswap.  tmpfs cannot be remounted with the
option after the fact; unmount it and run this script again:

    sudo umount $target
    sudo $0
EOF
        exit 1
    fi
else
    mount -t tmpfs \
        -o "size=${size},noswap,uid=${uid},gid=${gid},mode=0755" \
        tmpfs "$target"
    echo "mounted: $(findmnt -no SOURCE,FSTYPE,OPTIONS --target "$target")"
fi

line="tmpfs ${target} tmpfs rw,nosuid,nodev,size=${size},uid=${uid},gid=${gid},mode=0755,noswap 0 0"
if grep -qsE "^[^#][^[:space:]]*[[:space:]]+${target}[[:space:]]" /etc/fstab; then
    echo "fstab: entry for ${target} already present"
else
    backup="/etc/fstab.bak.$(date +%Y%m%d%H%M%S)"
    cp -a /etc/fstab "$backup"
    printf '%s\n' "$line" >> /etc/fstab
    echo "fstab: backed up to ${backup} and added:"
    echo "  ${line}"
fi

install -d -o "$uid" -g "$gid" -m 0755 "${target}/vgap-arena"
echo "work dir: ${target}/vgap-arena"

# Hard verification: the whole point is noswap, so fail loudly otherwise.
if [[ "$(findmnt -no FSTYPE --target "${target}/vgap-arena")" != "tmpfs" ]] \
    || ! mount_options "${target}/vgap-arena" | grep -qx noswap; then
    echo "error: ${target} is not a tmpfs mounted with noswap" >&2
    findmnt --target "${target}/vgap-arena" >&2 || true
    exit 1
fi
echo "verify  : $(findmnt -no TARGET,FSTYPE,OPTIONS --target "${target}/vgap-arena")"
