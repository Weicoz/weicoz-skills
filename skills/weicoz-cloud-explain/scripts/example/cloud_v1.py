"""虚构预约平台 v1。列表代表本地待发队列。"""


def cancel(booking, minutes_left, cutoff=30):
    if minutes_left < cutoff:
        return "已过取消时间"
    booking["state"] = "已取消"
    return "取消成功"


def join_waitlist(waitlist, member):
    waitlist.append(member)
    return "已加入候补"


def enqueue(queue, member, text):
    queue.append((member, text))
    return "已排队"
