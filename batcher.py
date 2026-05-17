"""Notification batching — prevents spam, groups into digest when rate-limited"""

import asyncio
import logging
import time

import config

log = logging.getLogger("batcher")


class NotificationBatcher:
    def __init__(self, max_per_minute=None, min_delay=None, digest_threshold=None):
        self.queue = asyncio.Queue()
        self.max_per_minute = max_per_minute or config.NOTIFICATIONS_PER_MIN
        self.min_delay = min_delay or config.NOTIFICATION_DELAY_SEC
        self.digest_threshold = digest_threshold or config.DIGEST_THRESHOLD
        self._sent_times = []
        self._send_func = None

    def _rate_ok(self):
        """Check if we can send without exceeding rate limit."""
        now = time.time()
        self._sent_times = [t for t in self._sent_times if now - t < 60]
        return len(self._sent_times) < self.max_per_minute

    async def enqueue(self, giveaway_data):
        """Add a giveaway notification to the queue. Priority items bypass batching."""
        if giveaway_data.pop("_priority", False):
            # High-value — send immediately, bypass queue
            try:
                await self._send_func(single=giveaway_data)
            except Exception as e:
                log.error(f"Priority notification error: {e}")
                # Fallback to queue
                await self.queue.put(giveaway_data)
            self._sent_times.append(time.time())
            return
        await self.queue.put(giveaway_data)

    async def run(self, send_func):
        """Main loop. send_func(single=dict|None, digest=list|None)."""
        self._send_func = send_func
        log.info("Notification batcher started")
        while True:
            try:
                # Wait for the first item
                data = await self.queue.get()

                if self._rate_ok():
                    # Normal single notification
                    try:
                        await send_func(single=data)
                    except Exception as e:
                        log.error(f"Notification send error: {e}")
                    self._sent_times.append(time.time())
                    await asyncio.sleep(self.min_delay)
                else:
                    # Rate limit hit — drain queue into digest
                    items = [data]
                    # Wait briefly for more items to arrive
                    await asyncio.sleep(2.0)
                    while not self.queue.empty():
                        try:
                            items.append(self.queue.get_nowait())
                        except asyncio.QueueEmpty:
                            break
                    log.info(f"Rate-limited: batching {len(items)} giveaways into digest")
                    try:
                        await send_func(digest=items)
                    except Exception as e:
                        log.error(f"Digest send error: {e}")
                    self._sent_times.append(time.time())
                    # Wait longer after digest to let rate limit window slide
                    await asyncio.sleep(10.0)

            except asyncio.CancelledError:
                break
            except Exception as e:
                log.error(f"Batcher error: {e}")
                await asyncio.sleep(1)
