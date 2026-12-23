"""Example second contract for an HTTP API returning one order per response."""
from pydantic import BaseModel, Field
from psycopg.types.json import Jsonb

from ..pipeline import Dataset


class Order(BaseModel):
    order_id: str = Field(min_length=1)
    quantity: int = Field(strict=True, gt=0)
    unit_price_cents: int = Field(strict=True, ge=0)


def load_order(db, partition, order, request_id, received):
    data = order.model_dump()
    data["total_cents"] = order.quantity * order.unit_price_cents
    return db.execute("""INSERT INTO processed.records AS old
        (dataset_id,record_key,request_id,data) VALUES ('orders',%s,%s,%s)
        ON CONFLICT (dataset_id,record_key) DO UPDATE SET
        data=excluded.data, request_id=excluded.request_id, loaded_at=clock_timestamp()
        WHERE old.data IS DISTINCT FROM excluded.data""",
        (order.order_id, request_id, Jsonb(data))).rowcount


ORDERS = Dataset("orders", Order, load_order)
