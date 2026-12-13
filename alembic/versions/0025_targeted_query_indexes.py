"""Add composite indexes for tenant-scoped filters and common sort paths.

Revision ID: 0025
Revises: 0024
"""
from alembic import op


revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None


INDEXES = (
    ("ix_kinyo_orders_tenant_created_number", "kinyo_orders", ["tenant_id", "created_at", "number"]),
    ("ix_kinyo_orders_tenant_status_number", "kinyo_orders", ["tenant_id", "status", "number"]),
    ("ix_kinyo_products_tenant_status_created", "kinyo_products", ["tenant_id", "status", "created_at"]),
    ("ix_kinyo_product_collections_tenant_collection_product", "kinyo_product_collections", ["tenant_id", "collection_id", "product_id"]),
)


def upgrade() -> None:
    # Avoid holding write-blocking table locks while building indexes on busy tenant tables.
    with op.get_context().autocommit_block():
        for name, table, columns in INDEXES:
            op.create_index(name, table, columns, postgresql_concurrently=True)


def downgrade() -> None:
    with op.get_context().autocommit_block():
        for name, table, _ in reversed(INDEXES):
            op.drop_index(name, table_name=table, postgresql_concurrently=True)
