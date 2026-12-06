from pathlib import Path
from html import escape
import streamlit as st
import plotly.io as pio
import plotly.graph_objects as go
import pandas as pd

ICONS = dict(zip(['Network Dashboard','Inventory Management','Predictive Intelligence','Expiry Intelligence','Stock Exchange','Procurement Planning','AI Decision Centre','Reports & Analytics','Emergency Simulator','Model Validation','Digital Twin','Resilience Lab'],['◈','▤','↗','◷','⇄','▣','✦','▥','⚡','◎','◇','⬡']))
MEDICINE_COLORS = {
    "Medicine P": "#F59E0B",
    "Medicine Q": "#A78BFA",
    "Medicine X": "#06B6D4",
    "Medicine Y": "#F472B6",
    "Medicine Z": "#10B981",
}
NETWORK_COLOR = "#3B82F6"
STOCKOUT_RISK_COLORS = {
    "High": "#EF4444",
    "Medium": "#F59E0B",
    "Low": "#10B981",
}
EXPIRY_RISK_COLORS = {
    "Critical": "#EF4444",
    "High": "#F59E0B",
    "Monitor": "#10B981",
}
IMAGE_DIR = Path(__file__).with_name('assets') / 'images'
FACILITY_IMAGES = [
    ('facility-exterior.jpg', 'Representative hospital exterior for the simulated facility.'),
    ('facility-room-01.jpg', 'Representative hospital room for the simulated facility.'),
    ('facility-room-02.jpg', 'Representative hospital ward for the simulated facility.'),
    ('facility-room-03.jpg', 'Representative hospital room with medical equipment.'),
    ('facility-operating-room.jpg', 'Representative hospital operating room for the simulated facility.'),
]
def setup():
    st.markdown('<style>'+Path(__file__).with_name('premium.css').read_text()+'</style>',unsafe_allow_html=True)
    pio.templates['medisync']=go.layout.Template(layout=dict(paper_bgcolor='rgba(0,0,0,0)',plot_bgcolor='rgba(0,0,0,0)',font=dict(color='#c5d4e9',family='Arial'),colorway=list(MEDICINE_COLORS.values())+[NETWORK_COLOR],xaxis=dict(gridcolor='#26364e',zerolinecolor='#34455e'),yaxis=dict(gridcolor='#26364e',zerolinecolor='#34455e'),margin=dict(l=15,r=15,t=55,b=25),hoverlabel=dict(bgcolor='#17263d',font_color='#ffffff')))
    pio.templates.default='medisync'
def hero():
    st.markdown('''<div class="hero"><svg class="network-art" viewBox="0 0 420 240" aria-hidden="true"><g fill="none" stroke="#60dfff" opacity=".35"><circle cx="230" cy="120" r="85"/><circle cx="230" cy="120" r="108" stroke-dasharray="4 8"/><path d="M230 120L85 55 350 45 330 190 120 195 230 120 350 45 M230 120L330 190 M85 55L120 195"/></g><g fill="#69e4ff">'''+''.join(f'<circle cx="{x}" cy="{y}" r="20" opacity=".12"/><circle cx="{x}" cy="{y}" r="6"/>' for x,y in [(85,55),(350,45),(330,190),(120,195),(230,120)])+'''</g><path d="M230 98v44M208 120h44" stroke="#c2f6ff" stroke-width="7" stroke-linecap="round"/></svg><div class="hero-copy"><div class="eyebrow">MEDISYNC / NETWORK COMMAND</div><h1>MediSync AI</h1><h2>Intelligent Healthcare Supply Network</h2><p>Predict shortages. Coordinate resources. Protect continuity of care.</p><div class="eyebrow">SIMULATED NETWORK • NO LIVE HOSPITAL CONNECTION</div></div></div>''',unsafe_allow_html=True)
def facility_cards(inventory,facilities,forecast):
    grid = st.grid(3, min_column_width=240, gap='medium')
    for index, r in enumerate(facilities.itertuples()):
        units=int(inventory.loc[inventory.facility==r.facility,'quantity'].sum()); risks=int(((forecast.facility==r.facility)&(forecast.risk=='High')).sum())
        image, alt = FACILITY_IMAGES[index % len(FACILITY_IMAGES)]
        with grid.cell():
            with st.container(border=True, height='stretch', key=f'facility_card_{index}'):
                st.image(IMAGE_DIR / image, caption='Representative imagery', width='stretch', alt=alt)
                st.caption(f'{r.city} · SIMULATED FACILITY')
                st.markdown(f'**{escape(r.facility)}**')
                st.markdown(f'### {units:,}')
                st.caption('Stock units')
                st.badge(f'{risks} high-risk pairs', color='red' if risks else 'green')
def feature_image(filename, alt):
    with st.container(key='page_feature_image'):
        st.image(IMAGE_DIR / filename, caption='Representative imagery', width='stretch', alt=alt)
def heatmap(inventory):
    p=inventory.pivot_table(index='facility',columns='medicine',values='quantity',aggfunc='sum',fill_value=0)
    fig=go.Figure()
    max_quantity=max(float(p.to_numpy().max()),1) if p.size else 1
    for medicine in p.columns:
        color=MEDICINE_COLORS.get(medicine,'#94A3B8')
        fig.add_trace(go.Heatmap(z=p[[medicine]].to_numpy(),x=[medicine],y=p.index.tolist(),zmin=0,zmax=max_quantity,colorscale=[[0,'#17223b'],[1,color]],showscale=False,hovertemplate='%{y}<br>%{x}: %{z} units<extra></extra>'))
        fig.add_trace(go.Scatter(x=[None],y=[None],name=medicine,mode='markers',marker=dict(color=color,symbol='square',size=10),hoverinfo='skip'))
    fig.update_layout(height=360,title='Inventory distribution',yaxis=dict(autorange='reversed'),legend=dict(orientation='h',y=-0.18,x=0),margin=dict(b=65))
    return fig
def depletion(forecast,facility):
    fig=go.Figure()
    for r in forecast[forecast.facility==facility].itertuples():
        color=MEDICINE_COLORS.get(r.medicine,'#94A3B8')
        days=list(range(15)); fig.add_trace(go.Scatter(x=days,y=[max(0,r.quantity-r.daily_use*d) for d in days],name=r.medicine,mode='lines',line=dict(color=color,width=2),fill='tozeroy' if len(fig.data)==0 else None))
    fig.update_layout(title='Projected stock depletion · constant demand',xaxis_title='Days ahead',yaxis_title='Units',height=350);return fig
def expiry_chart(expiry):
    d=expiry.sort_values('days_to_expiry').copy();d['label']=d['medicine']+' · '+d['facility']+' · '+d['batch']
    fig=go.Figure()
    for medicine, batches in d.groupby('medicine',sort=False):
        risk_colors=[EXPIRY_RISK_COLORS.get(risk,'#94A3B8') for risk in batches['risk']]
        fig.add_trace(go.Bar(x=batches['days_to_expiry'],y=batches['label'],name=medicine,orientation='h',marker=dict(color=MEDICINE_COLORS.get(medicine,'#94A3B8'),line=dict(color=risk_colors,width=2)),customdata=batches[['quantity','risk']].to_numpy(),hovertemplate='%{y}<br>%{x} days until expiry<br>Quantity: %{customdata[0]} units<br>Risk: %{customdata[1]}<extra></extra>'))
    for risk, color in EXPIRY_RISK_COLORS.items():
        if risk in d['risk'].values:
            fig.add_trace(go.Scatter(x=[None],y=[None],name=f'{risk} risk',mode='markers',marker=dict(color='#17223b',line=dict(color=color,width=2),symbol='square',size=10),hoverinfo='skip'))
    fig.update_layout(barmode='overlay',height=max(360,25*len(d)),title='Days until batch expiry',yaxis=dict(autorange='reversed',title=None),legend=dict(orientation='h',y=-0.12,x=0),margin=dict(b=70))
    fig.add_vline(x=30,line_dash='dash',line_color=STOCKOUT_RISK_COLORS['Medium'])
    return fig
