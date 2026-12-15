# Slice & Co: stores, menu, suppliers, staff

## Stores

STORE id=mission-01 | name=Slice & Co Mission | city=San Francisco | address=812 Valencia St | aliases=Mission; Valencia; Valencia St; Slice on Valencia; @sliceco_mission
STORE id=soma-02 | name=Slice & Co SoMa | city=San Francisco | address=455 Folsom St | aliases=SoMa; Folsom; Folsom St; Slice on Folsom; @sliceco_soma
STORE id=oakland-03 | name=Slice & Co Oakland | city=Oakland | address=2201 Telegraph Ave | aliases=Oakland; Telegraph; Telegraph Ave; Slice on Telegraph; @sliceco_oakland
STORE id=berkeley-04 | name=Slice & Co Berkeley | city=Berkeley | address=2150 Shattuck Ave | aliases=Berkeley; Shattuck; Shattuck Ave; Slice on Shattuck; @sliceco_berkeley
STORE id=paloalto-05 | name=Slice & Co Palo Alto | city=Palo Alto | address=340 University Ave | aliases=Palo Alto; University Ave; Slice on University; PA; @sliceco_paloalto

## Menu

MENU item=margherita | ingredients=dough; tomato sauce; mozzarella; basil; olive oil
MENU item=pepperoni | ingredients=dough; tomato sauce; mozzarella; pepperoni
MENU item=veggie | ingredients=dough; tomato sauce; mozzarella; mushrooms; bell peppers; red onion; black olives
MENU item=white pie | ingredients=dough; garlic cream; mozzarella; ricotta; garlic

## Suppliers

SUPPLIER id=sup-bellacasa | name=Bellacasa Foods | ingredient=tomato sauce | since=2025-03-01
SUPPLIER id=sup-redfield | name=Redfield Tomato Co | ingredient=tomato sauce | since=2026-12-14 | stores=mission-01
SUPPLIER id=sup-norcal-mills | name=NorCal Mills | ingredient=flour | since=2024-06-01
SUPPLIER id=sup-goldenvale | name=Golden Vale Dairy | ingredient=mozzarella | since=2024-09-15

## Staff

STAFF id=emp-004 | store=mission-01 | role=store manager | name=Maria Ortiz | start_date=2024-08-01
STAFF id=emp-012 | store=mission-01 | role=line cook | name=Devon Price | start_date=2025-04-14
STAFF id=emp-031 | store=mission-01 | role=line cook | name=Jordan Lee | start_date=2026-12-15
STAFF id=emp-007 | store=soma-02 | role=store manager | name=Priya Nair | start_date=2024-08-01
STAFF id=emp-030 | store=soma-02 | role=line cook | name=Sam Okafor | start_date=2026-12-14
STAFF id=emp-009 | store=oakland-03 | role=store manager | name=Marcus Bell | start_date=2024-10-07
STAFF id=emp-018 | store=oakland-03 | role=delivery coordinator | name=Tina Alvarez | start_date=2025-09-02
STAFF id=emp-011 | store=berkeley-04 | role=store manager | name=Chris Wong | start_date=2025-01-20
STAFF id=emp-022 | store=berkeley-04 | role=cashier | name=Riley Chen | start_date=2025-11-03
STAFF id=emp-014 | store=paloalto-05 | role=store manager | name=Hannah Kim | start_date=2025-02-10
STAFF id=emp-025 | store=paloalto-05 | role=pizzaiolo | name=Luis Romero | start_date=2026-03-16
