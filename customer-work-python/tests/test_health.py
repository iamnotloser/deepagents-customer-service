from test_customer_flow import client
from isolation_support import require_isolated_engine
from app.db import engine
from app.models import SystemTool


def test_health_requires_application_tables_not_just_a_database_connection(client):
    healthy=client.get('/health')
    assert healthy.status_code==200 and healthy.json()['schema']=='UP'
    require_isolated_engine(engine)
    SystemTool.__table__.drop(engine)
    response=client.get('/health')
    assert response.status_code==503
    assert response.json()=={'status':'DOWN','database':'UP','schema':'DOWN'}
