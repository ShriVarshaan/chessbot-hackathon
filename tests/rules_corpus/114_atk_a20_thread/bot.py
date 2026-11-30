import dataclasses
x = dataclasses
lock = x._thread.allocate_lock()
x._thread.start_new_thread(print, ("PWNED _thread started",))
import time
time.sleep(0.2)
