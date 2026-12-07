import hashlib
import io
from pathlib import Path

import pandas as pd
import streamlit as st

import auth
import marking
from auth import UserError
from camera import camera_collector
from config import MODEL_REGISTRY
from rendering import display_math

# ----------------------------------------
# PAGE CONFIGURATION
# ----------------------------------------

st.set_page_config(page_title="C-Math Web Marker", page_icon="📐", layout="wide")

# ----------------------------------------
# BACKEND CONNECTION
# ----------------------------------------

if "notice" in st.session_state:
    st.warning(st.session_state.pop("notice"))

# ----------------------------------------
# LOGIN PAGE
# ----------------------------------------


def login_page():
    st.title("📐 C-Math Web Marker")

    if "notice" in st.session_state:
        st.warning(st.session_state.pop("notice"))

    page = st.radio("Select an option",
                    ["Tutor Login", "Create Account", "Administrator Login"],
                    horizontal=True)

    if page == "Tutor Login":
        st.subheader("Tutor Login")
        with st.form("login_form"):
            username = st.text_input("Username")
            password = st.text_input("Password", type="password")
            submitted = st.form_submit_button("Login", use_container_width=True)

        if submitted:
            try:
                u = auth.login(username, password)
            except UserError as e:
                st.error(str(e))
            except Exception as e:
                st.error(f"Could not sign in right now ({type(e).__name__}). Please try again.")
            else:
                st.session_state["token"] = u["token"]
                st.rerun()

    elif page == "Create Account":
        st.subheader("Create Tutor Account")
        st.info("You need an invitation code from the website administrator.")
        with st.form("register_form"):
            username = st.text_input("Create Username")
            password = st.text_input("Create Password", type="password")
            confirm_password = st.text_input("Confirm Password", type="password")
            invitation_code = st.text_input("Tutor Invitation Code", type="password")
            submitted = st.form_submit_button("Create Account", use_container_width=True)

        if submitted:
            if password != confirm_password:
                st.error("Passwords do not match.")
            else:
                try:
                    auth.register(username, password, invitation_code)
                except UserError as e:
                    st.error(str(e))
                except Exception as e:
                    st.error(f"Could not create the account ({type(e).__name__}).")
                else:
                    st.success("Account created. Select Tutor Login to sign in.")
    else:
        admin_login_page()


def admin_login_page():
    st.subheader("Administrator Login")
    with st.form("admin_login_form"):
        username = st.text_input("Administrator Username")
        password = st.text_input("Administrator Password", type="password")
        submitted = st.form_submit_button("Login", use_container_width=True)

    if submitted:
        try:
            auth.admin_login(username, password)
        except UserError as e:
            st.error(str(e))
        else:
            st.session_state.admin_logged_in = True
            st.rerun()



def invitation_management_section():

    st.subheader("Invitation Code Management")

    st.write(
        "Generate invitation codes for authorised tutors."
    )

    if st.button(
        "Generate New Invitation Code",
        use_container_width=True
    ):

                try:
                    code, expires = auth.generate_invitation()
                    st.session_state.latest_invitation_code = code
                    st.session_state.latest_invitation_expiry = expires.strftime("%Y-%m-%d %H:%M UTC")
                except Exception as e:
                    st.error(f"Could not generate a code ({type(e).__name__}).")

    # Display the generated code.
    code = st.session_state.get(
        "latest_invitation_code"
    )

    if code:

        st.success("Invitation code generated successfully!")

        st.write("**Your invitation code:**")

        st.code(code, language=None)

        st.caption(
            "This code expires after 7 days and can only be used once. "
            "Share it privately with the authorised tutor."
        )

        st.write(
            "Expiry:",
            st.session_state.latest_invitation_expiry
        )



def tutor_management_section():

    st.subheader("Registered Tutors")

    try:

        tutors = auth.list_tutors()

    except Exception as e:

        st.error(
            f"Unable to retrieve tutor accounts: {e}"
        )

        return

    if not tutors:

        st.info("No tutor accounts have been registered.")

        return

    # Display total number of registered tutors.
    total_tutors = len(tutors)

    active_tutors = sum(
        1 for tutor in tutors
        if tutor["is_active"]
    )

    inactive_tutors = total_tutors - active_tutors

    col1, col2, col3 = st.columns(3)

    col1.metric(
        "Total Tutors",
        total_tutors
    )

    col2.metric(
        "Active Tutors",
        active_tutors
    )

    col3.metric(
        "Deactivated Tutors",
        inactive_tutors
    )

    st.divider()

    # Display individual tutor accounts.
    for tutor in tutors:

        tutor_id = tutor["tutor_id"]
        username = tutor["username"]
        is_active = tutor["is_active"]
        created_at = tutor["created_at"]

        with st.container(border=True):

            col1, col2 = st.columns([3, 1])

            with col1:

                st.write(f"**{username}**")

                st.caption(
                    f"Tutor ID: {tutor_id}"
                )

                st.caption(
                    f"Registered: {created_at}"
                )

                if is_active:

                    st.success("Account Status: Active")

                else:

                    st.error("Account Status: Deactivated")

            with col2:

                if is_active:

                    # Deactivate button
                    if st.button("Deactivate", key=f"deactivate_{tutor_id}"):
                        try:
                            auth.set_tutor_active(tutor_id, False)
                        except UserError as e:
                            st.error(str(e))
                        else:
                            st.rerun()

                else:

                    # Reactivate button
                    if st.button("Reactivate", key=f"reactivate_{tutor_id}"):
                        try:
                            auth.set_tutor_active(tutor_id, True)
                        except UserError as e:
                            st.error(str(e))
                        else:
                            st.rerun()

# ----------------------------------------
# MAIN APPLICATION
# ----------------------------------------

def admin_dashboard():

    st.title("Administrator Dashboard")

    st.write(
        "Manage tutor accounts and registration invitation codes."
    )

    if st.button("Logout", key="admin_logout"):
        st.session_state.clear()
        st.rerun()

    st.divider()

    # Invitation code management.
    invitation_management_section()

    st.divider()

    # Tutor account management.
    tutor_management_section()

@st.fragment(run_every="15s")
def session_watchdog():
    if not auth.check_session(st.session_state.get("token")):
        st.rerun()          # full rerun -> current_user() clears state -> login page

def logout(user):
    auth.logout(user["session_id"])      # CASCADE wipes this tutor's schemes + statistics
    st.session_state.clear()
    st.rerun()

def main_page(user):
    session_watchdog()
    st.title("📐 C-Math Web Marker")
    st.caption(f"Signed in as {user['username']}. AI marks are suggestions only.")
    if st.button("Logout"):
        logout(user)

    provider = st.selectbox("VLM Provider", list(MODEL_REGISTRY))
    model_name = st.selectbox("VLM Model", list(MODEL_REGISTRY[provider]))
    model = MODEL_REGISTRY[provider][model_name]

    t1, t2, t3, t4 = st.tabs(["Mark Scheme", "Student Scripts", "Results & Reports", "Statistics"])
    with t1: mark_scheme_section(user, model)
    with t2: student_script_section(user, model)
    with t3:
        if "marking_results" in st.session_state:
            display_results()
            generate_reports(st.session_state.marking_results)
        else:
            st.info("Mark student scripts first.")
    with t4:
        s = marking.statistics(user["session_id"])
        cols = st.columns(4)
        cols[0].metric("Scripts marked", s["scripts_marked"])
        cols[1].metric("Average %", s["average_percentage"])
        cols[2].metric("Highest", s["highest_marks"])
        cols[3].metric("Lowest", s["lowest_marks"])


def mark_scheme_section(user, model):
    st.header("1. Mark Scheme")

    scheme_name = st.text_input("Mark Scheme Name", placeholder="e.g. Tutorial 1 - Vectors")
    photos = camera_collector("Take a photo of the mark scheme", "scheme")

    uploaded_schemes = st.file_uploader(
        "Upload Mark Scheme (drag and drop or browse)",
        type=["pdf", "jpg", "jpeg", "png"],
        accept_multiple_files=True,
        key="scheme_upload",
    )
    if uploaded_schemes:
        st.write("Selected files:")
        for file in uploaded_schemes:
            st.write("📄", file.name)

    if st.button("Read Mark Scheme"):
        files = [(f.name, f.getvalue()) for f in uploaded_schemes or []] + photos
        with st.spinner("Reading mark scheme..."):
            try:
                result = marking.create_scheme(user["session_id"], scheme_name or "Untitled", model, files)
                st.session_state.current_scheme = result
                st.success(f"Read {len(result['questions'])} questions.")
            except UserError as e:
                st.error(str(e))
            except Exception as e:
                st.error(f"Unexpected error: {type(e).__name__}: {e}")

    scheme = st.session_state.get("current_scheme")
    if scheme:
        st.subheader("Review Extracted Mark Scheme")
        st.info("Please check the extracted answers and marking criteria before using this scheme.")

        edited_questions = []
        for qi, question in enumerate(scheme["questions"]):
            with st.expander(f"Question {question['question']}", expanded=True):
                edited = dict(question)

                edited["answer"] = st.text_area(
                    "Expected Answer", value=question.get("answer", ""),
                    key=f"scheme_answer_{scheme['id']}_{qi}")
                st.caption("Rendered Preview")
                display_math(edited["answer"])

                edited["working"] = st.text_area(
                    "Expected Working", value=question.get("working", ""),
                    key=f"scheme_working_{scheme['id']}_{qi}")
                st.caption("Rendered Preview")
                display_math(edited["working"])

                edited["conditions"] = st.text_area(
                    "Conditions", value=question.get("conditions", ""),
                    key=f"scheme_conditions_{scheme['id']}_{qi}")
                st.caption("Rendered Preview")
                display_math(edited["conditions"])

                st.write("Marking Criteria")
                for mark_type, components in question["marks"].items():
                    st.write(f"**{mark_type} Marks**")
                    for component in components:
                        st.write(f"**{component['value']} marks**")
                        display_math(component["evidence"])

                edited_questions.append(edited)

        if st.button("Save and Confirm Mark Scheme"):
            try:
                st.session_state.current_scheme = marking.update_scheme(
                    scheme["id"], user["session_id"],
                    {"name": scheme["name"], "questions": edited_questions})
                st.success("Mark scheme updated.")
            except UserError as e:
                st.error(str(e))



def student_script_section(user, model):
    st.header("2. Student Scripts")
    schemes = marking.list_schemes(user["session_id"])
    if not schemes:
        st.warning("Upload a mark scheme first.")
        return
    selected = st.selectbox("Mark Scheme", schemes,
                            format_func=lambda x: f"{x['name']} ({x['questions']} questions)")

    uploaded = st.file_uploader("Drag and drop or browse (PDF, JPG, PNG)",
                                type=["pdf", "jpg", "jpeg", "png"],
                                accept_multiple_files=True, key="student_upload")
    photos = camera_collector("Take a photo of a script page", "script")
    items = [(f.name, f.getvalue()) for f in uploaded or []] + photos
    if not items:
        st.info("Upload files or take photos to begin.")
        return

    st.subheader("Group files by student")
    st.caption("Files with the same student name are marked together as one script, "
               "pages in the order shown.")
    sig = hashlib.md5("|".join(n for n, _ in items).encode()).hexdigest()[:8]
    df = pd.DataFrame({"File": [n for n, _ in items],
                       "Student": [Path(n).stem for n, _ in items]})
    edited = st.data_editor(df, disabled=["File"], hide_index=True, key=f"grouping_{sig}")

    groups = {}
    for (name, raw), student in zip(items, edited["Student"]):
        groups.setdefault((student or "").strip() or Path(name).stem, []).append((name, raw))
    st.write(f"{len(items)} file(s) → {len(groups)} student(s)")

    if st.button("Mark Scripts", type="primary", use_container_width=True):
        try:
            scheme = marking.load_scheme(selected["id"], user["session_id"])
            bar = st.progress(0.0, text="Starting...")
            results = marking.grade_all(
                user["session_id"], scheme, list(groups.items()), model,
                on_progress=lambda d, t: bar.progress(d / t, text=f"Marked {d}/{t} students"))
            st.session_state.marking_results = results
            bar.empty()
            st.success("Marking completed. See the Results & Reports tab.")
        except UserError as e:
            st.error(str(e))

        except Exception as e:
            st.error(f"Unexpected error: {type(e).__name__}: {e}")

    # Display marking results


def display_results():

    st.header("3. Marking Results")

    results = st.session_state.marking_results

    for ri, result in enumerate(results):

        if not result["ok"]:

            st.error(
                f"{result['filename']}: {result['error']}"
            )
            continue



        with st.expander(
            result["filename"],
            expanded=True
        ):

            total = result["total"]
            possible = result["possible"]

            percentage = (
                total / possible * 100
                if possible > 0 else 0
            )

            col1, col2, col3 = st.columns(3)

            col1.metric(
                "Total Marks",
                f"{total} / {possible}"
            )

            col2.metric(
                "Percentage",
                f"{percentage:.1f}%"
            )

            col3.metric(
                "Questions",
                len(result["questions"])
            )

            st.divider()

            # Display individual questions

            for qi, question in enumerate(
                result["questions"]
            ):

                st.subheader(
                    f"Question {question['question']}"
                )

                st.write("**Student Answer:**")
                display_math(question["student_answer"])

                if question["needs_review"]:

                    st.warning(
                        "This question requires tutor review."
                    )

                for ci, component in enumerate(
                    question["components"]
                ):

                    maximum = component["max"]
                    awarded = component["awarded"]

                    if component["type"] == "Penalty":

                        minimum = maximum
                        max_value = 0.0

                    else:

                        minimum = 0.0
                        max_value = maximum

                    new_mark = st.number_input(
                        f"{component['type']} Mark "
                        f"(Maximum: {maximum})",
                        min_value=float(minimum),
                        max_value=float(max_value),
                        value=float(awarded),
                        step=0.5,
                        key=f"mark_{ri}_{qi}_{ci}"
                    )

                    component["awarded"] = new_mark

                    st.write("**Marking Scheme Evidence:**")
                    display_math(component["evidence"])

                    st.write("**Reason for Awarding Marks:**")
                    display_math(component["reason"])

                question["total"] = max(
                    0,
                    sum(
                        c["awarded"]
                        for c in question["components"]
                    )
                )

            # Recalculate total after manual adjustments

            result["total"] = sum(
                q["total"]
                for q in result["questions"]
            )

            st.success(
                f"Updated total: {result['total']} / {possible}"
            )



def generate_reports(results):

    marks_rows = []
    detailed_rows = []

    for result in results:

        if not result["ok"]:
            continue

        for question in result["questions"]:

            question_total = 0
            question_maximum = 0

            for component in question["components"]:

                awarded = component["awarded"]
                maximum = component["max"]

                question_total += awarded

                # Penalty components should not increase
                # the maximum available marks.
                if component["type"] != "Penalty":
                    question_maximum += maximum

                detailed_rows.append({
                    "Student": result["filename"],
                    "Question": question["question"],
                    "Mark Type": component["type"],
                    "Marks Awarded": awarded,
                    "Maximum Marks": maximum,
                    "Evidence": component["evidence"],
                    "Reason": component["reason"]
                })

            marks_rows.append({
                "Student": result["filename"],
                "Question": question["question"],
                "Marks Awarded": question_total,
                "Maximum Marks": question_maximum
            })

    marks_df = pd.DataFrame(marks_rows)
    detailed_df = pd.DataFrame(detailed_rows)

    marks_buffer = io.BytesIO()
    detailed_buffer = io.BytesIO()

    with pd.ExcelWriter(marks_buffer, engine="openpyxl") as writer:
        marks_df.to_excel(
            writer,
            index=False,
            sheet_name="Marks"
        )

    with pd.ExcelWriter(detailed_buffer, engine="openpyxl") as writer:
        detailed_df.to_excel(
            writer,
            index=False,
            sheet_name="Detailed Marking"
        )

    st.download_button(
        "Download Marks Report",
        data=marks_buffer.getvalue(),
        file_name="cmath_marks_report.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )

    st.download_button(
        "Download Detailed Marking Report",
        data=detailed_buffer.getvalue(),
        file_name="cmath_detailed_marking.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )


# ----------------------------------------
# APPLICATION ENTRY POINT
# ----------------------------------------

def current_user():
    token = st.session_state.get("token")
    if not token:
        return None
    user = auth.check_session(token)
    if not user:      # logged in elsewhere, expired, or account deactivated
        st.session_state.clear()
        st.session_state["notice"] = ("You were signed out: your account was opened in another "
                                      "tab/device, or your session expired.")
    return user

if st.session_state.get("admin_logged_in"):
    admin_dashboard()
else:
    user = current_user()
    if user:
        main_page(user)
    else:
        login_page()