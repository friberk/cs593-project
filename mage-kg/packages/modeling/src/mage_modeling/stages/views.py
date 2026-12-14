"""The views stage (step 6): no agent; the model's views are computed from its facts."""

from mage_modeling.recipe import Stage
from mage_modeling.views import views_documents

VIEWS = Stage(
    "views",
    needs=frozenset({"parts"}),
    gives=frozenset({"views"}),
    before=None,
    after=None,
    compute=views_documents,
)
