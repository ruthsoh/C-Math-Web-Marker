import io
import streamlit as st
from PIL import Image

def camera_collector(label, key):
    store, counter = f"{key}_photos", f"{key}_cam_n"
    st.session_state.setdefault(store, [])
    st.session_state.setdefault(counter, 0)

    shot = st.camera_input(label, key=f"{key}_cam_{st.session_state[counter]}")
    if shot is not None and st.button("Add this photo", key=f"{key}_add"):
        buf = io.BytesIO()
        Image.open(shot).convert("RGB").save(buf, "JPEG", quality=90)
        st.session_state[counter] += 1
        st.session_state[store].append((f"{key}_photo_{st.session_state[counter]}.jpg", buf.getvalue()))
        st.rerun()

    for i, (name, data) in enumerate(st.session_state[store]):
        c1, c2 = st.columns([1, 5])
        c1.image(data, width=80)
        c2.write(name)
        if c2.button("Remove", key=f"{key}_rm_{i}_{name}"):
            st.session_state[store].pop(i)
            st.rerun()
    return list(st.session_state[store])      # [(filename, jpeg_bytes)]