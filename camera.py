import base64
from pathlib import Path

import streamlit as st
import streamlit.components.v1 as components

# Custom camera widget (camera_component/index.html): live preview, Capture, and a
# Switch camera button that works for front/back phone cameras and multiple webcams.
_cam = components.declare_component(
    "cmath_camera", path=str(Path(__file__).parent / "camera_component"))


def camera_collector(label, key):
    store, counter, seen = f"{key}_photos", f"{key}_cam_n", f"{key}_cam_seen"
    st.session_state.setdefault(store, [])
    st.session_state.setdefault(counter, 0)

    st.caption(label)
    shot = _cam(key=f"{key}_cam", default=None)
    if shot and shot.get("id") != st.session_state.get(seen):
        st.session_state[seen] = shot["id"]
        raw = base64.b64decode(shot["data"].split(",", 1)[1])
        st.session_state[counter] += 1
        st.session_state[store].append((f"{key}_photo_{st.session_state[counter]}.jpg", raw))

    for i, (name, data) in enumerate(st.session_state[store]):
        c1, c2 = st.columns([1, 5])
        c1.image(data, width=80)
        c2.write(name)
        if c2.button("Remove", key=f"{key}_rm_{name}"):
            st.session_state[store].pop(i)
            st.rerun()
    if st.session_state[store] and st.button("Clear all photos", key=f"{key}_clear"):
        st.session_state[store] = []
        st.rerun()
    return list(st.session_state[store])      # [(filename, jpeg_bytes)]
