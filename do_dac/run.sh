#!/bin/bash
# Dựng hai "máy" ảo (network namespace) nối nhau bằng một sợi cáp ảo (veth), rồi chạy thí nghiệm.
#
#     [server 10.0.0.1] vs ======== vc [client 10.0.0.2]
#
# Chạy trong Linux/WSL, không cần sudo:
#     bash do_dac/run.sh                 toàn bộ (khoảng 30 phút)
#     bash do_dac/run.sh --quick         chạy thử vài phút
#     bash do_dac/run.sh --only KB4      một kịch bản
# Không đụng tới mạng thật của máy: mạng ảo tự biến mất khi chạy xong.
cd "$(dirname "$0")/.." || exit 1

exec unshare --user --map-root-user --net bash -c '
    ip link set lo up
    unshare --net sleep infinity &
    export CLIENT_NS=$!
    trap "kill $CLIENT_NS" EXIT
    # đợi tiến trình con vào namespace mới
    while [ "$(readlink /proc/$CLIENT_NS/ns/net)" = "$(readlink /proc/self/ns/net)" ]; do sleep 0.05; done
    in_client="nsenter -t $CLIENT_NS -n"

    ip link add vs type veth peer name vc netns "$CLIENT_NS"
    ip addr add 10.0.0.1/24 dev vs
    ip link set vs up
    $in_client ip addr add 10.0.0.2/24 dev vc
    $in_client ip link set vc up
    $in_client ip link set lo up

    PYTHONDONTWRITEBYTECODE=1 python3 do_dac/run.py "$@"
' bash "$@"
