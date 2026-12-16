from .client import *
from .company import *
from .custom_field import *
from .invoice import *
from .notification import *
from .order import *
from .order_item import *
from .payment import *
from .payment_void import *
from .permission import *
from .billing_due import *
from .requests import *
from .role import *
from .task import *
from .task_template import *
from .user import *
from .workflow import *
from .integration import *
from .service_plan import *
from .client_service import *
from .inventory import *
# schemas/network.py deleted (Cycle 2 D6, revision c2d_graph_removal — the
# network graph is gone); .topology (D5) is its replacement.
from .playbook import *
from .insight import *
# Cycle 5 Phase 1: network configuration (TR-069 / GenieACS)
from .device_credential import *
from .acs_registration import *
from .provisioning_settings import *
from .device_action_log import *
# uplink-mobile integration (rs1/tc1/uf1/pi1)
from .mobile_integration import *
# ca1: collection areas (back-office Configuración -> Áreas de cobro)
from .collection_area import *

# Rebuild models with forward references to resolve circular dependencies
from .order import OrderOut
from .billing_due import (
    OrderGenerationResponse,
    GeneratedOrdersWithGaps,
    RegeneratePeriodResponse,
)

OrderOut.model_rebuild()
OrderGenerationResponse.model_rebuild()
GeneratedOrdersWithGaps.model_rebuild()
RegeneratePeriodResponse.model_rebuild()
# wb1: menú del bot de WhatsApp por cablera
from .whatsapp_bot import *
# wf1: workflow engine v2 (doc 63-workflow-engine)
from .workflow_v2 import *
# dm1: custom SNMP device metrics (doc 75)
from .device_metric import *
