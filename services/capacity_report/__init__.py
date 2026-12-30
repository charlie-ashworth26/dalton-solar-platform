"""
Capacity Report - admin-only view of open Perch capacity across UBS markets.

Independent of the enrollment flow by design: nothing in the enrollment,
capacity-check, product-selection, contract or submission code imports this
package, and this package only READS from shared modules (Perch settings and
signing, the capacity parser, the program catalogue, the markets list).

    settings.py   feature flag and operating limits
    classify.py   what each Perch answer means (ok / no capacity / failure)
    client.py     raw market reads: live Perch, or the production fixture
    store.py      database access, including the refresh lock
    sweep.py      the refresh itself
"""
