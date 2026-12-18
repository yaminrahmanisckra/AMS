from flask import Blueprint


blcdp_bp = Blueprint(
    'blcdp',
    __name__,
    template_folder='templates',
)

from . import models  # noqa: E402, F401
from . import routes  # noqa: E402, F401
