import asyncio
import uuid
from typing import Dict, Set

class ConnectionManager:
    def __init__(self):
        # Maps shop_id to a set of active asyncio.Queues
        self.active_connections: Dict[uuid.UUID, Set[asyncio.Queue]] = {}

    def subscribe(self, shop_id: uuid.UUID) -> asyncio.Queue:
        queue = asyncio.Queue()
        if shop_id not in self.active_connections:
            self.active_connections[shop_id] = set()
        self.active_connections[shop_id].add(queue)
        return queue

    def unsubscribe(self, shop_id: uuid.UUID, queue: asyncio.Queue):
        if shop_id in self.active_connections:
            self.active_connections[shop_id].discard(queue)
            if not self.active_connections[shop_id]:
                del self.active_connections[shop_id]

    def notify(self, shop_id: uuid.UUID, message: str = "refresh"):
        if shop_id in self.active_connections:
            for queue in self.active_connections[shop_id]:
                queue.put_nowait(message)

manager = ConnectionManager()
