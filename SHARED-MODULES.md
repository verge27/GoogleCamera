# Shared CameraKit modules

`camera_db.py`, `spatial_index.py`, `geo_utils.py`, `config.py` and `update_db.py`
are vendored from the owned CameraKit repository (MIT, copyright Vettontide).
The original source baseline is `520c3d3c2c156dd675cfb5ffd00d8d7fbc093ada`.
These copies include the accompanying, currently uncommitted maintenance repairs.
The existing MIT notice in LICENSE remains applicable and unchanged.

Keep these five files identical when releasing this paired maintenance change.
They allow a GoogleCamera download to run without a sibling CameraKit checkout.
Use separate virtual environments for the two apps: their historical top-level
module names overlap. Do not install both wheels into the same environment.

Tests and public-provider calls use no real credentials. Hardware and paid API
acceptance remain separate from local test/build verification.
