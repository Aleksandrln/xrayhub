"""common/threads.py: ожидание задач пула."""
import threading

from common.threads import ThreadPool, join


def test_join_after_close():
    """Пул закрыт (выход из программы): ожидающие и поздние задачи отменены, join на них не висит."""
    pool, gate, ran = ThreadPool("t", 1, lambda *e: None), threading.Event(), []
    tasks = [pool.submit(gate.wait, 5), pool.submit(ran.append, 1)]
    waiter = threading.Thread(target=join, args=(tasks,), daemon=True)
    waiter.start()
    pool.close()
    tasks.append(pool.submit(ran.append, 2))
    gate.set()
    waiter.join(3)
    late = threading.Thread(target=join, args=(tasks,), daemon=True)
    late.start()
    late.join(3)
    assert not waiter.is_alive() and not late.is_alive() and ran == []
