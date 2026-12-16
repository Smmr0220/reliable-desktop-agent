#!/bin/bash
# Run generated code with the trial profile as its only writable host mount.
set -eu
if [[ "$1" != "--inside" ]]; then
    profile=$1
    language=$2
    [[ -d "$profile" && "$profile" == */desktop-trial-*/profile ]]
    [[ "$language" == "python" || "$language" == "bash" ]]
    root=$(mktemp -d /tmp/desktop-trial-root.XXXXXXXX)
    trap 'rmdir -- "$root"' EXIT
    timeout -k 2s 35s unshare --user --map-root-user --mount --propagation private \
        --net --ipc --uts --pid --fork --kill-child /bin/bash "$0" --inside "$profile" "$language" "$root"
    exit
fi
profile=$2
language=$3
root=$4
mount -t tmpfs -o size=128m,nosuid,nodev tmpfs "$root"
mkdir -p "$root"/{usr,dev,tmp,work/profile}
stdlib=$(python3 -c 'import sysconfig; print(sysconfig.get_path("stdlib"))')
multiarch=$(python3 -c 'import sysconfig; print(sysconfig.get_config_var("MULTIARCH"))')
for runtime in /usr/bin /usr/lib64 "/usr/lib/$multiarch" "$stdlib"; do
    mkdir -p "$root$runtime"
    mount --bind "$runtime" "$root$runtime"
    mount -o remount,bind,ro,nosuid,nodev "$root$runtime"
done
ln -s usr/bin "$root/bin"
ln -s usr/lib "$root/lib"
ln -s usr/lib64 "$root/lib64"
mount --bind "$profile" "$root/work/profile"
touch "$root/dev/null" "$root/dev/urandom"
mount --bind /dev/null "$root/dev/null"
mount --bind /dev/urandom "$root/dev/urandom"
runner=(/usr/bin/python3 -)
if [[ "$language" == "bash" ]]; then runner=(/bin/bash --noprofile --norc -s); fi
exec env -i PATH=/usr/bin:/bin HOME=/work DESKTOP_PROFILE=/work/profile LANG=C.UTF-8 \
    /usr/sbin/chroot "$root" /usr/bin/setpriv --no-new-privs --bounding-set=-all \
    --inh-caps=-all --ambient-caps=-all --securebits=+noroot,+noroot_locked \
    /usr/bin/prlimit --cpu=30 --fsize=33554432 --as=1073741824 \
    /bin/bash -c 'cd /work && exec "$@"' desktop-trial "${runner[@]}"
