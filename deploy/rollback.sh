#!/usr/bin/env bash
source "$(dirname "$0")/common.sh"

# Called with the lock held, also after a failed upgrade.
go_back() {
    local automatic=$1
    different_previous || die "There is no earlier image to go back to."
    echo "If the new version changed the data, restore the backup from before the update first."
    compose stop app office
    if ! docker run --rm -i --network none --read-only --user 1000:1000 \
        --cap-drop ALL --security-opt no-new-privileges --tmpfs /tmp:rw,nosuid,nodev,size=1g \
        -v "$app/data:/check:ro" "$image:previous" python - < "$deploy/check_rollback.py" \
        >/dev/null 2>&1; then
        echo "Cannot verify the old version can read these files. Restore the pre-update backup." >&2
        if [[ $automatic == no ]]; then compose start app office; fi
        exit 20
    fi

    docker tag "$image:current" "$image:before-rollback"
    docker tag "$image:previous" "$image:current"
    if ! start_app; then
        docker tag "$image:before-rollback" "$image:current"
        if [[ $automatic == no ]]; then start_app; fi
        die "The previous version did not start. You may need the backup from before the update."
    fi
    # Both names now point at the same image. Never turn a second click into an upgrade.
    docker image rm "$image:previous" "$image:before-rollback" >/dev/null
    echo "The previous version is running again."
}

if [[ ${BASH_SOURCE[0]} == "$0" ]]; then
    lock_server
    check_firewall
    go_back no
fi
