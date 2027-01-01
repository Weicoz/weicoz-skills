"""虚构项目，使用预约平台 v1。"""

import cloud_v1 as cloud


def cancel_booking(booking, minutes_left):
    return cloud.cancel(booking, minutes_left, cutoff=60)


def join_waitlist(waitlist, member):
    if member in waitlist:
        return "已在候补名单"
    waitlist.append(member)
    return "候补成功"


def on_vacancy(waitlist, queue, reminders_enabled):
    if reminders_enabled and waitlist:
        return cloud.enqueue(queue, waitlist[0], "有空位，请确认")
    return "未提醒"


def check_delivery(receipt, adapter):
    return adapter.lookup(receipt)
