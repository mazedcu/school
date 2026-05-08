from django.shortcuts import render, redirect, get_object_or_404
from django.http import HttpResponse
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.db.models import Count, Q, Avg
from django.utils import timezone
from decimal import Decimal
import datetime

from accounts.models import User
from academics.models import ClassGroup, Section, Subject
from students.models import StudentProfile, ParentProfile
from django.core.mail import send_mail
from django.conf import settings as django_settings
from timetable.models import TimeSlot, TimetableEntry
from timetable.services import generate_timetable_entry
from timetable.pdf_utils import generate_section_timetable_pdf, generate_teacher_timetable_pdf
from attendance.models import Attendance
from exams.models import AssessmentType, SubjectWeighting, WeightingComponent, AssessmentRecord, StudentScore, GradeSetting, SubjectComment
from finance.models import FeeStructure, Invoice, Payment


def _send_credential_email(email, username, password, name, role, section=None):
    """Send login credentials to a user via email."""
    if not email:
        return  # Skip if no email provided
    section_str = str(section) if section else 'Not Assigned'
    subject = f'SMS Pro — Your {role} Account Credentials'
    message = (
        f"Dear {name},\n\n"
        f"Your {role} account has been created at SMS Pro School Management System.\n\n"
        f"Login Credentials:\n"
        f"  Username: {username}\n"
        f"  Password: {password}\n"
        f"  Section: {section_str}\n\n"
        f"Login URL: http://127.0.0.1:8000/login/\n\n"
        f"Please change your password after first login.\n\n"
        f"Regards,\nSMS Pro Administration"
    )
    try:
        send_mail(subject, message, django_settings.DEFAULT_FROM_EMAIL, [email])
    except Exception:
        pass  # Silently fail in dev


# ─── Home & Router ───────────────────────────────────────────────────────────

def home_view(request):
    if request.user.is_authenticated:
        return redirect('dashboard_router')
    return redirect('login')

@login_required
def dashboard_router(request):
    if request.user.role == User.Role.ADMIN:
        return redirect('admin_dashboard')
    elif request.user.role == User.Role.TEACHER:
        return redirect('teacher_dashboard')
    elif request.user.role == User.Role.STUDENT:
        return redirect('student_dashboard')
    elif request.user.role == User.Role.PARENT:
        return redirect('parent_dashboard')
    return redirect('home')


# ─── ADMIN Dashboard ─────────────────────────────────────────────────────────

@login_required
def admin_dashboard(request):
    if request.user.role != User.Role.ADMIN:
        return redirect('dashboard_router')

    today = timezone.now().date()
    total_students = User.objects.filter(role=User.Role.STUDENT).count()
    total_teachers = User.objects.filter(role=User.Role.TEACHER).count()
    total_sections = Section.objects.count()

    today_attendance = Attendance.objects.filter(date=today)
    present_today = today_attendance.filter(status=Attendance.Status.PRESENT).count()
    total_today = today_attendance.count()
    attendance_pct = round((present_today / total_today * 100), 1) if total_today > 0 else 0

    unpaid_invoices = Invoice.objects.filter(status=Invoice.Status.UNPAID).count()

    context = {
        'total_students': total_students,
        'total_teachers': total_teachers,
        'total_sections': total_sections,
        'attendance_pct': attendance_pct,
        'unpaid_invoices': unpaid_invoices,
    }
    return render(request, 'dashboard/admin_dashboard.html', context)


# ─── TEACHER Dashboard ───────────────────────────────────────────────────────

@login_required
def teacher_dashboard(request):
    if request.user.role != User.Role.TEACHER:
        return redirect('dashboard_router')

    my_entries = TimetableEntry.objects.filter(teacher=request.user).select_related('section', 'subject', 'time_slot')
    my_sections = Section.objects.filter(timetable_entries__teacher=request.user).distinct()
    pending_assessments = AssessmentRecord.objects.filter(
        section__in=my_sections
    ).order_by('-date_conducted')[:5]

    context = {
        'my_entries': my_entries,
        'my_sections': my_sections,
        'pending_assessments': pending_assessments,
        'section_count': my_sections.count(),
    }
    return render(request, 'dashboard/teacher_dashboard.html', context)


# ─── STUDENT Dashboard ───────────────────────────────────────────────────────

@login_required
def student_dashboard(request):
    if request.user.role != User.Role.STUDENT:
        return redirect('dashboard_router')

    profile = StudentProfile.objects.filter(user=request.user).first()
    section = profile.section if profile else None

    # Calculate attendance
    total_att = Attendance.objects.filter(student=request.user).count()
    present_att = Attendance.objects.filter(student=request.user, status=Attendance.Status.PRESENT).count()
    att_pct = round((present_att / total_att * 100), 1) if total_att > 0 else 0

    # Calculate grades per subject
    grades = []
    if section:
        subjects = Subject.objects.filter(assessmentrecord__section=section).distinct()
        for subj in subjects:
            score = _calculate_student_grade(request.user, subj, section)
            grades.append({'subject': subj, 'score': score})

    # Timetable for the student's section
    timetable = []
    if section:
        timetable = TimetableEntry.objects.filter(section=section).select_related('subject', 'teacher', 'time_slot').order_by('time_slot__day', 'time_slot__start_time')

    # Invoices
    invoices = Invoice.objects.filter(student=request.user).order_by('-issued_date')[:5]

    context = {
        'profile': profile,
        'section': section,
        'att_pct': att_pct,
        'grades': grades,
        'timetable': timetable,
        'invoices': invoices,
    }
    return render(request, 'dashboard/student_dashboard.html', context)


# ─── PARENT Dashboard ────────────────────────────────────────────────────────

@login_required
def parent_dashboard(request):
    if request.user.role != User.Role.PARENT:
        return redirect('dashboard_router')

    parent_profile = ParentProfile.objects.filter(user=request.user).first()
    children_data = []

    if parent_profile:
        for child in parent_profile.children.all():
            profile = StudentProfile.objects.filter(user=child).first()
            section = profile.section if profile else None

            # Attendance
            total_att = Attendance.objects.filter(student=child).count()
            present_att = Attendance.objects.filter(student=child, status=Attendance.Status.PRESENT).count()
            att_pct = round((present_att / total_att * 100), 1) if total_att > 0 else 0

            # Grades
            grades = []
            if section:
                grade_settings = GradeSetting.objects.all()
                subjects = Subject.objects.filter(assessmentrecord__section=section).distinct()
                for subj in subjects:
                    score = _calculate_student_grade(child, subj, section)
                    letter = _get_letter_grade(score, grade_settings)
                    grades.append({'subject': subj, 'score': score, 'letter': letter['letter']})

            # Fee status
            invoices = Invoice.objects.filter(student=child).order_by('-issued_date')[:5]

            children_data.append({
                'child': child,
                'profile': profile,
                'section': section,
                'att_pct': att_pct,
                'grades': grades,
                'invoices': invoices,
            })

    context = {
        'children_data': children_data,
    }
    return render(request, 'dashboard/parent_dashboard.html', context)



# ─── Student Profiles (Admin list + detail/edit) ─────────────────────────────

@login_required
def student_profiles(request):
    """Admin: list all students with their profile info."""
    if request.user.role != User.Role.ADMIN:
        return redirect('dashboard_router')

    section_filter = request.GET.get('section', '')
    sections = Section.objects.select_related('class_group').all()

    if section_filter:
        profiles = StudentProfile.objects.filter(section_id=section_filter).select_related('user', 'section__class_group')
    else:
        profiles = StudentProfile.objects.all().select_related('user', 'section__class_group')

    context = {
        'profiles': profiles,
        'sections': sections,
        'selected_section': section_filter,
    }
    return render(request, 'dashboard/student_profiles.html', context)


@login_required
def student_profile_detail(request, student_id):
    """View/Edit a student's profile. Admin can edit, student can only view their own."""
    student = get_object_or_404(User, pk=student_id, role=User.Role.STUDENT)
    profile = StudentProfile.objects.filter(user=student).first()
    is_admin = request.user.role == User.Role.ADMIN
    is_own = request.user == student

    if not is_admin and not is_own:
        return redirect('dashboard_router')

    if not profile:
        profile = StudentProfile.objects.create(user=student)

    sections = Section.objects.select_related('class_group').all()
    grade_settings = GradeSetting.objects.all()

    # Handle edit (admin only)
    if request.method == 'POST' and is_admin:
        profile.section_id = request.POST.get('section') or None
        profile.roll_number = request.POST.get('roll_number', '').strip()
        profile.address = request.POST.get('address', '').strip()
        profile.guardian_name = request.POST.get('guardian_name', '').strip()
        profile.guardian_phone = request.POST.get('guardian_phone', '').strip()
        dob = request.POST.get('date_of_birth', '').strip()
        profile.date_of_birth = dob if dob else None

        # Update user fields
        student.first_name = request.POST.get('first_name', '').strip()
        student.last_name = request.POST.get('last_name', '').strip()
        student.email = request.POST.get('email', '').strip()
        student.phone = request.POST.get('phone', '').strip()
        student.save()
        profile.save()
        messages.success(request, f"Profile for {student.get_full_name() or student.username} updated.")
        return redirect('student_profile_detail', student_id=student.id)

    section = profile.section

    # Performance data
    total_att = Attendance.objects.filter(student=student).count()
    present_att = Attendance.objects.filter(student=student, status=Attendance.Status.PRESENT).count()
    att_pct = round((present_att / total_att * 100), 1) if total_att > 0 else 0

    grades = []
    overall_total = Decimal('0')
    subject_count = 0
    if section:
        subjects = Subject.objects.filter(assessmentrecord__section=section).distinct()
        for subj in subjects:
            score = _calculate_student_grade(student, subj, section)
            letter = _get_letter_grade(score, grade_settings)
            grades.append({'subject': subj, 'score': score, 'letter': letter['letter'], 'remark': letter['remark']})
            overall_total += score
            subject_count += 1
    overall_avg = round(overall_total / subject_count, 1) if subject_count > 0 else 0

    invoices = Invoice.objects.filter(student=student).order_by('-issued_date')[:5]

    # Parent info
    parent_profiles = ParentProfile.objects.filter(children=student)
    parent_users = [pp.user for pp in parent_profiles]

    context = {
        'student': student,
        'profile': profile,
        'section': section,
        'sections': sections,
        'is_admin': is_admin,
        'att_pct': att_pct,
        'att_total': total_att,
        'att_present': present_att,
        'grades': grades,
        'overall_avg': overall_avg,
        'invoices': invoices,
        'parent_users': parent_users,
    }
    return render(request, 'dashboard/student_profile_detail.html', context)


# ─── User Management (Admin) ─────────────────────────────────────────────────

@login_required
def manage_users(request):
    if request.user.role != User.Role.ADMIN:
        return redirect('dashboard_router')

    if request.method == 'POST':
        action = request.POST.get('action', 'create_user')

        if action == 'delete_user':
            uid = request.POST.get('user_id')
            target = get_object_or_404(User, pk=uid)
            if target == request.user:
                messages.error(request, "You cannot delete your own account.")
            else:
                uname = target.username
                target.delete()
                messages.success(request, f"User '{uname}' deleted.")
            return redirect('manage_users')

        # ── Create a new user ────────────────────────────────────────────────
        username = request.POST.get('username', '').strip()
        password = request.POST.get('password', '').strip()
        first_name = request.POST.get('first_name', '').strip()
        last_name = request.POST.get('last_name', '').strip()
        role = request.POST.get('role', User.Role.STUDENT)
        section_id = request.POST.get('section', '')
        student_email = request.POST.get('student_email', '').strip()
        parent_email = request.POST.get('parent_email', '').strip()
        roll_number = request.POST.get('roll_number', '').strip()

        if not username or not password:
            messages.error(request, "Username and password are required.")
        elif User.objects.filter(username=username).exists():
            messages.error(request, f"Username '{username}' already exists.")
        else:
            user = User.objects.create_user(
                username=username, password=password,
                first_name=first_name, last_name=last_name,
                role=role, email=student_email
            )

            if role == User.Role.STUDENT:
                # Create StudentProfile with section
                section = Section.objects.filter(id=section_id).first() if section_id else None
                StudentProfile.objects.create(user=user, section=section, roll_number=roll_number)

                # Auto-create parent account
                parent_username = f"parent_{username}"
                parent_password = f"parent{password}"
                parent_user = User.objects.create_user(
                    username=parent_username, password=parent_password,
                    first_name=f"Parent of {first_name}", last_name=last_name,
                    role=User.Role.PARENT, email=parent_email
                )
                parent_profile = ParentProfile.objects.create(user=parent_user)
                parent_profile.children.add(user)

                # Send credential emails
                _send_credential_email(
                    student_email or '', username, password,
                    f"{first_name} {last_name}".strip() or username,
                    'Student', section
                )
                _send_credential_email(
                    parent_email or '', parent_username, parent_password,
                    f"Parent of {first_name} {last_name}".strip(),
                    'Parent', section
                )

                section_name = section if section else "Unassigned"
                messages.success(request, f"Student '{username}' created in {section_name}. Parent account '{parent_username}' auto-created. Credential emails sent.")
            else:
                messages.success(request, f"User '{username}' created as {user.get_role_display()}.")

        return redirect('manage_users')

    users = User.objects.all().order_by('role', 'username')
    sections = Section.objects.select_related('class_group').all()

    # Build user data with parent connections
    user_data = []
    for u in users:
        parent_of = ''
        child_of = ''
        if u.role == User.Role.PARENT:
            pp = ParentProfile.objects.filter(user=u).first()
            if pp:
                parent_of = ", ".join([c.get_full_name() or c.username for c in pp.children.all()])
        if u.role == User.Role.STUDENT:
            parents = ParentProfile.objects.filter(children=u)
            child_of = ", ".join([p.user.get_full_name() or p.user.username for p in parents])
        user_data.append({'user': u, 'parent_of': parent_of, 'child_of': child_of})

    context = {
        'user_data': user_data,
        'all_users': users,
        'sections': sections,
        'roles': User.Role.choices,
    }
    return render(request, 'dashboard/manage_users.html', context)



# ─── Timetable Generation (Admin) ────────────────────────────────────────────

@login_required
def timetable_gen(request):
    if request.user.role != User.Role.ADMIN:
        return redirect('dashboard_router')

    if request.method == 'POST':
        action = request.POST.get('action', 'add_entry')

        if action == 'add_slot':
            # ── Create a new TimeSlot ──────────────────────────────────────────
            day = request.POST.get('day', '').strip()
            start = request.POST.get('start_time', '').strip()
            end   = request.POST.get('end_time', '').strip()
            if day and start and end:
                try:
                    TimeSlot.objects.get_or_create(day=day, start_time=start, defaults={'end_time': end})
                    messages.success(request, f"Time slot {day} {start}-{end} added.")
                except Exception as e:
                    messages.error(request, f"Time slot error: {e}")
            else:
                messages.error(request, "All time slot fields are required.")

        elif action == 'delete_slot':
            # ── Delete a TimeSlot ──────────────────────────────────────────────
            slot_id = request.POST.get('slot_id')
            slot = get_object_or_404(TimeSlot, pk=slot_id)
            try:
                slot.delete()
                messages.success(request, "Time slot deleted.")
            except Exception as e:
                messages.error(request, f"Cannot delete: {e}")

        elif action == 'delete_entry':
            # ── Delete a TimetableEntry ────────────────────────────────────────
            entry_id = request.POST.get('entry_id')
            entry = get_object_or_404(TimetableEntry, pk=entry_id)
            entry.delete()
            messages.success(request, "Timetable entry deleted.")

        else:
            # ── Assign a TimetableEntry ───────────────────────────────────────
            section_id   = request.POST.get('section')
            subject_id   = request.POST.get('subject')
            teacher_id   = request.POST.get('teacher')
            time_slot_id = request.POST.get('time_slot')
            room         = request.POST.get('room', '').strip()
            try:
                section    = Section.objects.get(id=section_id)
                subject    = Subject.objects.get(id=subject_id)
                teacher    = User.objects.get(id=teacher_id)
                time_slot  = TimeSlot.objects.get(id=time_slot_id)
                success, msg = generate_timetable_entry(section, subject, teacher, time_slot, room=room)
                if success:
                    messages.success(request, msg)
                else:
                    messages.error(request, msg)
            except Exception as e:
                messages.error(request, f"Error: {str(e)}")

        return redirect('timetable_gen')

    sections   = Section.objects.all()
    subjects   = Subject.objects.all()
    teachers   = User.objects.filter(role=User.Role.TEACHER)
    time_slots = TimeSlot.objects.all()
    entries    = TimetableEntry.objects.all().select_related(
        'section__class_group', 'subject', 'teacher', 'time_slot'
    ).order_by('time_slot__day', 'time_slot__start_time')

    DAY_CHOICES = [
        ("monday",    "Monday"),
        ("tuesday",   "Tuesday"),
        ("wednesday", "Wednesday"),
        ("thursday",  "Thursday"),
        ("friday",    "Friday"),
        ("saturday",  "Saturday"),
        ("sunday",    "Sunday"),
    ]

    context = {
        'sections':   sections,
        'subjects':   subjects,
        'teachers':   teachers,
        'time_slots': time_slots,
        'entries':    entries,
        'day_choices': DAY_CHOICES,
    }
    return render(request, 'dashboard/timetable_gen.html', context)


@login_required
def view_timetable(request):
    """Class-wise visual timetable grid view."""
    sections = Section.objects.all()
    selected_section_id = request.GET.get('section', '')
    selected_section = None
    grid_rows = []
    day_order = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday']
    day_labels_map = {'monday': 'Mon', 'tuesday': 'Tue', 'wednesday': 'Wed',
                      'thursday': 'Thu', 'friday': 'Fri', 'saturday': 'Sat', 'sunday': 'Sun'}
    active_days = []
    day_headers = []

    if selected_section_id:
        selected_section = Section.objects.filter(id=selected_section_id).first()
        if selected_section:
            entries = TimetableEntry.objects.filter(section=selected_section).select_related(
                'subject', 'teacher', 'time_slot'
            )

            # Build lookup: (day, start_time, end_time) -> entry
            lookup = {}
            for e in entries:
                key = (e.time_slot.day, str(e.time_slot.start_time), str(e.time_slot.end_time))
                lookup[key] = e

            # Determine active days
            active_day_set = set(e.time_slot.day for e in entries)
            active_days = [d for d in day_order if d in active_day_set]
            if not active_days:
                active_days = day_order[:5]

            day_headers = [{'key': d, 'label': day_labels_map.get(d, d)} for d in active_days]

            # Get unique time slots
            unique_times = TimeSlot.objects.values_list('start_time', 'end_time').distinct().order_by('start_time')

            # Build grid rows
            for start_time, end_time in unique_times:
                time_label = f"{start_time.strftime('%H:%M')} - {end_time.strftime('%H:%M')}"
                cells = []
                for day in active_days:
                    entry = lookup.get((day, str(start_time), str(end_time)))
                    cells.append({
                        'entry': entry,
                        'subject': entry.subject.name if entry else '',
                        'teacher': (entry.teacher.get_full_name() or entry.teacher.username) if entry else '',
                        'room': entry.room if entry and entry.room else '',
                    })
                grid_rows.append({
                    'time': time_label,
                    'cells': cells,
                })

    context = {
        'sections': sections,
        'selected_section': selected_section,
        'selected_section_id': selected_section_id,
        'grid_rows': grid_rows,
        'day_headers': day_headers,
    }
    return render(request, 'dashboard/view_timetable.html', context)


@login_required
def download_timetable_pdf(request, section_id):
    """Download class-wise timetable as PDF. Available to admin and students of that section."""
    section = get_object_or_404(Section, pk=section_id)

    # Access control: admin can download any, students only their own section
    user = request.user
    if user.role == User.Role.STUDENT:
        profile = StudentProfile.objects.filter(user=user).first()
        if not profile or profile.section_id != section.id:
            messages.error(request, "You can only download your own class timetable.")
            return redirect('dashboard_router')
    elif user.role not in [User.Role.ADMIN, User.Role.TEACHER]:
        return redirect('dashboard_router')

    pdf_buffer = generate_section_timetable_pdf(section)
    filename = f"timetable_{section.class_group.name}_{section.name}.pdf".replace(' ', '_')

    response = HttpResponse(pdf_buffer.read(), content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response


@login_required
def download_teacher_timetable_pdf(request):
    """Download teacher's own timetable as PDF."""
    if request.user.role != User.Role.TEACHER:
        return redirect('dashboard_router')

    pdf_buffer = generate_teacher_timetable_pdf(request.user)
    teacher_name = (request.user.get_full_name() or request.user.username).replace(' ', '_')
    filename = f"timetable_{teacher_name}.pdf"

    response = HttpResponse(pdf_buffer.read(), content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response

@login_required
def report_settings(request):
    if request.user.role not in [User.Role.ADMIN, User.Role.TEACHER]:
        return redirect('dashboard_router')

    if request.method == 'POST':
        section_id = request.POST.get('section')
        subject_id = request.POST.get('subject')
        try:
            section = Section.objects.get(id=section_id)
            subject = Subject.objects.get(id=subject_id)
        except (Section.DoesNotExist, Subject.DoesNotExist):
            messages.error(request, "Invalid section or subject.")
            return redirect('report_settings')

        profile, created = SubjectWeighting.objects.get_or_create(
            section=section, subject=subject, academic_year=section.academic_year,
            defaults={'teacher': request.user}
        )
        # Clear old components
        profile.components.all().delete()

        total_weight = Decimal('0')
        assessment_types = AssessmentType.objects.all()
        for at in assessment_types:
            w = request.POST.get(f'weight_{at.id}', '0')
            try:
                w = Decimal(w)
            except Exception:
                w = Decimal('0')
            if w > 0:
                WeightingComponent.objects.create(weighting_profile=profile, assessment_type=at, weight_percentage=w)
                total_weight += w

        if total_weight != Decimal('100'):
            messages.warning(request, f"Weights saved but total is {total_weight}%, not 100%. Please adjust.")
        else:
            messages.success(request, f"Weights for {subject.name} in {section} saved successfully (100%).")
        return redirect('report_settings')

    sections = Section.objects.all()
    subjects = Subject.objects.all()
    assessment_types = AssessmentType.objects.all()
    existing = SubjectWeighting.objects.all().select_related('section', 'subject').prefetch_related('components__assessment_type')

    context = {
        'sections': sections,
        'subjects': subjects,
        'assessment_types': assessment_types,
        'existing_weightings': existing,
    }
    return render(request, 'dashboard/report_settings.html', context)


# ─── Mark Attendance (Teacher) ────────────────────────────────────────────────

@login_required
def mark_attendance(request):
    if request.user.role not in [User.Role.ADMIN, User.Role.TEACHER]:
        return redirect('dashboard_router')

    sections = Section.objects.all()
    selected_section = None
    students_list = []
    selected_date = timezone.now().date().isoformat()

    if request.method == 'GET' and request.GET.get('section'):
        section_id = request.GET.get('section')
        selected_date = request.GET.get('date', selected_date)
        selected_section = Section.objects.filter(id=section_id).first()
        if selected_section:
            profiles = StudentProfile.objects.filter(section=selected_section).select_related('user')
            for p in profiles:
                existing = Attendance.objects.filter(student=p.user, date=selected_date).first()
                students_list.append({
                    'user': p.user,
                    'roll': p.roll_number,
                    'existing_status': existing.status if existing else '',
                })

    if request.method == 'POST':
        section_id = request.POST.get('section_id')
        date_str = request.POST.get('date')
        selected_section = Section.objects.filter(id=section_id).first()
        if selected_section:
            profiles = StudentProfile.objects.filter(section=selected_section).select_related('user')
            for p in profiles:
                status = request.POST.get(f'status_{p.user.id}', 'present')
                Attendance.objects.update_or_create(
                    student=p.user, date=date_str,
                    defaults={'section': selected_section, 'status': status, 'marked_by': request.user}
                )
            messages.success(request, f"Attendance saved for {selected_section} on {date_str}.")
        return redirect(f'/mark_attendance/?section={section_id}&date={date_str}')

    context = {
        'sections': sections,
        'selected_section': selected_section,
        'students_list': students_list,
        'selected_date': selected_date,
    }
    return render(request, 'dashboard/mark_attendance.html', context)


# ─── Create Assessment & Enter Marks (Teacher) ───────────────────────────────

@login_required
def manage_assessments(request):
    if request.user.role not in [User.Role.ADMIN, User.Role.TEACHER]:
        return redirect('dashboard_router')

    if request.method == 'POST':
        title = request.POST.get('title', '').strip()
        section_id = request.POST.get('section')
        subject_id = request.POST.get('subject')
        assessment_type_id = request.POST.get('assessment_type')
        total_marks = request.POST.get('total_marks', '100')
        date_conducted = request.POST.get('date_conducted', timezone.now().date().isoformat())

        try:
            section = Section.objects.get(id=section_id)
            subject = Subject.objects.get(id=subject_id)
            assessment_type = AssessmentType.objects.get(id=assessment_type_id)
            record = AssessmentRecord.objects.create(
                section=section, subject=subject, assessment_type=assessment_type,
                title=title, total_marks=Decimal(total_marks), date_conducted=date_conducted
            )
            messages.success(request, f"Assessment '{title}' created. Now enter marks.")
            return redirect(f'/enter_marks/{record.id}/')
        except Exception as e:
            messages.error(request, str(e))
        return redirect('manage_assessments')

    sections = Section.objects.all()
    subjects = Subject.objects.all()
    assessment_types = AssessmentType.objects.all()
    recent = AssessmentRecord.objects.all().select_related('section__class_group', 'subject', 'assessment_type').order_by('-date_conducted')[:20]

    context = {
        'sections': sections,
        'subjects': subjects,
        'assessment_types': assessment_types,
        'recent_assessments': recent,
    }
    return render(request, 'dashboard/manage_assessments.html', context)


@login_required
def enter_marks(request, assessment_id):
    if request.user.role not in [User.Role.ADMIN, User.Role.TEACHER]:
        return redirect('dashboard_router')

    assessment = get_object_or_404(AssessmentRecord, pk=assessment_id)
    profiles = StudentProfile.objects.filter(section=assessment.section).select_related('user')

    if request.method == 'POST':
        for p in profiles:
            marks = request.POST.get(f'marks_{p.user.id}', '')
            if marks:
                try:
                    m = Decimal(marks)
                    StudentScore.objects.update_or_create(
                        assessment=assessment, student=p.user,
                        defaults={'marks_obtained': m}
                    )
                except Exception:
                    pass
        messages.success(request, f"Marks saved for '{assessment.title}'.")
        return redirect(f'/enter_marks/{assessment_id}/')

    students_marks = []
    for p in profiles:
        existing = StudentScore.objects.filter(assessment=assessment, student=p.user).first()
        students_marks.append({
            'user': p.user,
            'roll': p.roll_number,
            'marks': existing.marks_obtained if existing else '',
        })

    context = {
        'assessment': assessment,
        'students_marks': students_marks,
    }
    return render(request, 'dashboard/enter_marks.html', context)


# ─── Student Report Card ─────────────────────────────────────────────────────

@login_required
def view_reports(request):
    """Admin/Teacher view: list students and link to their report cards."""
    if request.user.role not in [User.Role.ADMIN, User.Role.TEACHER]:
        return redirect('dashboard_router')

    section_id = request.GET.get('section', '')
    sections = Section.objects.all()
    students = []

    if section_id:
        profiles = StudentProfile.objects.filter(section_id=section_id).select_related('user', 'section')
    else:
        profiles = StudentProfile.objects.all().select_related('user', 'section')

    for p in profiles:
        students.append({
            'user': p.user,
            'profile': p,
        })

    context = {
        'sections': sections,
        'students': students,
        'selected_section': section_id,
    }
    return render(request, 'dashboard/view_reports.html', context)


@login_required
def student_report(request, student_id=None):
    """View a student's complete report card with weighted grades, letter grades, and comments."""
    viewer = request.user
    printable = request.GET.get('print', '') == '1'

    if student_id:
        student = get_object_or_404(User, pk=student_id, role=User.Role.STUDENT)
    elif viewer.role == User.Role.STUDENT:
        student = viewer
    else:
        return redirect('view_reports')

    if viewer.role == User.Role.STUDENT and viewer != student:
        return redirect('dashboard_router')

    profile = StudentProfile.objects.filter(user=student).first()
    section = profile.section if profile else None
    grade_settings = GradeSetting.objects.all()

    grades = []
    overall_total = Decimal('0')
    subject_count = 0
    if section:
        subjects = Subject.objects.filter(assessmentrecord__section=section).distinct()
        for subj in subjects:
            score = _calculate_student_grade(student, subj, section)
            letter = _get_letter_grade(score, grade_settings)
            comment_obj = SubjectComment.objects.filter(
                student=student, subject=subj, section=section, academic_year=section.academic_year
            ).first()
            grades.append({
                'subject': subj,
                'score': score,
                'letter': letter['letter'],
                'remark': letter['remark'],
                'grade_point': letter['grade_point'],
                'details': _get_grade_details(student, subj, section),
                'comment': comment_obj.comment if comment_obj else '',
            })
            overall_total += score
            subject_count += 1

    overall_avg = round(overall_total / subject_count, 1) if subject_count > 0 else 0
    overall_letter = _get_letter_grade(overall_avg, grade_settings)

    context = {
        'student': student,
        'profile': profile,
        'section': section,
        'grades': grades,
        'overall_avg': overall_avg,
        'overall_letter': overall_letter,
        'grade_settings': grade_settings,
    }

    if printable:
        return render(request, 'dashboard/report_card_print.html', context)
    return render(request, 'dashboard/student_report.html', context)


@login_required
def grade_settings_view(request):
    """Admin: configure letter grade boundaries."""
    if request.user.role != User.Role.ADMIN:
        return redirect('dashboard_router')

    if request.method == 'POST':
        action = request.POST.get('action')

        if action == 'add':
            letter = request.POST.get('letter', '').strip()
            min_s = request.POST.get('min_score', '0')
            max_s = request.POST.get('max_score', '100')
            gp = request.POST.get('grade_point', '0')
            remark = request.POST.get('remark', '').strip()
            try:
                GradeSetting.objects.create(
                    letter=letter, min_score=Decimal(min_s), max_score=Decimal(max_s),
                    grade_point=Decimal(gp), remark=remark
                )
                messages.success(request, f"Grade '{letter}' added.")
            except Exception as e:
                messages.error(request, str(e))

        elif action == 'delete':
            grade_id = request.POST.get('grade_id')
            GradeSetting.objects.filter(id=grade_id).delete()
            messages.success(request, "Grade deleted.")

        return redirect('grade_settings')

    existing = GradeSetting.objects.all()
    context = {'grades': existing}
    return render(request, 'dashboard/grade_settings.html', context)


@login_required
def subject_comments_view(request):
    """Teacher: add comments for students per subject."""
    if request.user.role not in [User.Role.ADMIN, User.Role.TEACHER]:
        return redirect('dashboard_router')

    sections = Section.objects.all()
    subjects = Subject.objects.all()
    selected_section = None
    selected_subject = None
    students_comments = []

    if request.method == 'POST':
        section_id = request.POST.get('section_id')
        subject_id = request.POST.get('subject_id')
        section = Section.objects.filter(id=section_id).first()
        subject = Subject.objects.filter(id=subject_id).first()
        if section and subject:
            profiles = StudentProfile.objects.filter(section=section).select_related('user')
            for p in profiles:
                comment_text = request.POST.get(f'comment_{p.user.id}', '').strip()
                if comment_text:
                    SubjectComment.objects.update_or_create(
                        student=p.user, subject=subject, section=section, academic_year=section.academic_year,
                        defaults={'comment': comment_text, 'commented_by': request.user}
                    )
            messages.success(request, f"Comments saved for {subject.name} in {section}.")
        return redirect(f'/subject_comments/?section={section_id}&subject={subject_id}')

    if request.GET.get('section') and request.GET.get('subject'):
        selected_section = Section.objects.filter(id=request.GET['section']).first()
        selected_subject = Subject.objects.filter(id=request.GET['subject']).first()
        if selected_section and selected_subject:
            profiles = StudentProfile.objects.filter(section=selected_section).select_related('user')
            for p in profiles:
                existing = SubjectComment.objects.filter(
                    student=p.user, subject=selected_subject, section=selected_section,
                    academic_year=selected_section.academic_year
                ).first()
                students_comments.append({
                    'user': p.user,
                    'roll': p.roll_number,
                    'comment': existing.comment if existing else '',
                })

    context = {
        'sections': sections,
        'subjects': subjects,
        'selected_section': selected_section,
        'selected_subject': selected_subject,
        'students_comments': students_comments,
    }
    return render(request, 'dashboard/subject_comments.html', context)


# ─── Finance Views (Admin) ───────────────────────────────────────────────────

@login_required
def manage_finance(request):
    if request.user.role != User.Role.ADMIN:
        return redirect('dashboard_router')

    if request.method == 'POST':
        action = request.POST.get('action')

        if action == 'create_fee':
            class_group_id = request.POST.get('class_group')
            name = request.POST.get('fee_name', '').strip()
            amount = request.POST.get('amount', '0')
            academic_year = request.POST.get('academic_year', '2026')
            try:
                cg = ClassGroup.objects.get(id=class_group_id)
                FeeStructure.objects.create(class_group=cg, name=name, amount=Decimal(amount), academic_year=academic_year)
                messages.success(request, f"Fee '{name}' created for {cg.name}.")
            except Exception as e:
                messages.error(request, str(e))

        elif action == 'issue_invoice':
            student_id = request.POST.get('student')
            fee_id = request.POST.get('fee_structure')
            due_date = request.POST.get('due_date')
            try:
                student = User.objects.get(id=student_id, role=User.Role.STUDENT)
                fee = FeeStructure.objects.get(id=fee_id)
                Invoice.objects.create(student=student, fee_structure=fee, amount_due=fee.amount, due_date=due_date)
                messages.success(request, f"Invoice issued to {student.username} for Rs.{fee.amount}.")
            except Exception as e:
                messages.error(request, str(e))

        elif action == 'record_payment':
            invoice_id = request.POST.get('invoice')
            pay_amount = request.POST.get('pay_amount', '0')
            method = request.POST.get('method', 'cash')
            try:
                inv = Invoice.objects.get(id=invoice_id)
                Payment.objects.create(invoice=inv, amount=Decimal(pay_amount), method=method)
                messages.success(request, f"Payment of Rs.{pay_amount} recorded for Invoice #{inv.pk}.")
            except Exception as e:
                messages.error(request, str(e))

        return redirect('manage_finance')

    fee_structures = FeeStructure.objects.all().select_related('class_group')
    invoices = Invoice.objects.all().select_related('student', 'fee_structure').order_by('-issued_date')
    class_groups = ClassGroup.objects.all()
    students = User.objects.filter(role=User.Role.STUDENT)

    context = {
        'fee_structures': fee_structures,
        'invoices': invoices,
        'class_groups': class_groups,
        'students': students,
    }
    return render(request, 'dashboard/manage_finance.html', context)


# ─── View My Timetable (Student) ─────────────────────────────────────────────

@login_required
def my_timetable(request):
    if request.user.role != User.Role.STUDENT:
        return redirect('dashboard_router')

    profile = StudentProfile.objects.filter(user=request.user).first()
    section = profile.section if profile else None
    grid_rows = []
    day_headers = []

    if section:
        day_order = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday']
        day_labels_map = {'monday': 'Mon', 'tuesday': 'Tue', 'wednesday': 'Wed',
                          'thursday': 'Thu', 'friday': 'Fri', 'saturday': 'Sat'}

        entries = TimetableEntry.objects.filter(section=section).select_related('subject', 'teacher', 'time_slot')
        lookup = {}
        for e in entries:
            lookup[(e.time_slot.day, str(e.time_slot.start_time))] = e

        active_day_set = set(e.time_slot.day for e in entries)
        active_days = [d for d in day_order if d in active_day_set]
        if not active_days:
            active_days = day_order[:5]
        day_headers = [{'key': d, 'label': day_labels_map.get(d, d)} for d in active_days]

        unique_times = TimeSlot.objects.values_list('start_time', 'end_time').distinct().order_by('start_time')
        for start_time, end_time in unique_times:
            time_label = f"{start_time.strftime('%H:%M')} - {end_time.strftime('%H:%M')}"
            cells = []
            for day in active_days:
                entry = lookup.get((day, str(start_time)))
                cells.append({
                    'subject': entry.subject.name if entry else '',
                    'teacher': (entry.teacher.get_full_name() or entry.teacher.username) if entry else '',
                })
            grid_rows.append({'time': time_label, 'cells': cells})

    context = {'section': section, 'grid_rows': grid_rows, 'day_headers': day_headers}
    return render(request, 'dashboard/my_timetable.html', context)


# ─── View My Attendance (Student) ────────────────────────────────────────────

@login_required
def my_attendance(request):
    if request.user.role != User.Role.STUDENT:
        return redirect('dashboard_router')

    records = Attendance.objects.filter(student=request.user).order_by('-date')[:30]
    total = Attendance.objects.filter(student=request.user).count()
    present = Attendance.objects.filter(student=request.user, status=Attendance.Status.PRESENT).count()
    att_pct = round((present / total * 100), 1) if total > 0 else 0

    context = {'records': records, 'att_pct': att_pct, 'total': total, 'present': present}
    return render(request, 'dashboard/my_attendance.html', context)


# ─── Class Management (Admin) ────────────────────────────────────────────────

@login_required
def manage_classes(request):
    if request.user.role != User.Role.ADMIN:
        return redirect('dashboard_router')

    if request.method == 'POST':
        action = request.POST.get('action')

        if action == 'add_class':
            name = request.POST.get('class_name', '').strip()
            order = request.POST.get('display_order', '0')
            if name:
                ClassGroup.objects.get_or_create(name=name, defaults={'display_order': int(order)})
                messages.success(request, f"Class '{name}' created.")

        elif action == 'add_section':
            class_id = request.POST.get('class_group')
            sec_name = request.POST.get('section_name', '').strip()
            year = request.POST.get('academic_year', '2026')
            if class_id and sec_name:
                cg = ClassGroup.objects.get(id=class_id)
                Section.objects.get_or_create(name=sec_name, class_group=cg, academic_year=year)
                messages.success(request, f"Section '{sec_name}' added to {cg.name}.")

        elif action == 'add_subject':
            subj_name = request.POST.get('subject_name', '').strip()
            subj_code = request.POST.get('subject_code', '').strip()
            if subj_name and subj_code:
                Subject.objects.get_or_create(code=subj_code, defaults={'name': subj_name})
                messages.success(request, f"Subject '{subj_name}' ({subj_code}) created.")

        elif action == 'add_timeslot':
            day = request.POST.get('day')
            start = request.POST.get('start_time')
            end = request.POST.get('end_time')
            if day and start and end:
                TimeSlot.objects.get_or_create(day=day, start_time=start, end_time=end)
                messages.success(request, f"Time slot {day} {start}-{end} created.")

        return redirect('manage_classes')

    class_groups = ClassGroup.objects.prefetch_related('sections').all()
    subjects = Subject.objects.all()
    time_slots = TimeSlot.objects.all()

    context = {
        'class_groups': class_groups,
        'subjects': subjects,
        'time_slots': time_slots,
        'day_choices': TimeSlot.DAY_CHOICES,
    }
    return render(request, 'dashboard/manage_classes.html', context)


# ─── Helper: Calculate weighted grade ─────────────────────────────────────────

def _calculate_student_grade(student, subject, section):
    """Calculate weighted final grade for a student in a subject."""
    try:
        weighting = SubjectWeighting.objects.get(
            section=section, subject=subject, academic_year=section.academic_year
        )
    except SubjectWeighting.DoesNotExist:
        # Fall back to simple average
        scores = StudentScore.objects.filter(student=student, assessment__subject=subject, assessment__section=section)
        if not scores.exists():
            return Decimal('0')
        total_pct = Decimal('0')
        count = 0
        for s in scores:
            if s.assessment.total_marks > 0:
                total_pct += (s.marks_obtained / s.assessment.total_marks) * 100
                count += 1
        return round(total_pct / count, 1) if count > 0 else Decimal('0')

    total_weighted = Decimal('0')
    for comp in weighting.components.all():
        weight = comp.weight_percentage / Decimal('100')
        scores = StudentScore.objects.filter(
            student=student,
            assessment__subject=subject,
            assessment__section=section,
            assessment__assessment_type=comp.assessment_type
        )
        if not scores.exists():
            continue
        total_pct = Decimal('0')
        count = 0
        for s in scores:
            if s.assessment.total_marks > 0:
                total_pct += (s.marks_obtained / s.assessment.total_marks) * 100
                count += 1
        if count > 0:
            avg = total_pct / count
            total_weighted += avg * weight
    return round(total_weighted, 1)


def _get_grade_details(student, subject, section):
    """Return breakdown by assessment type for report card."""
    details = []
    try:
        weighting = SubjectWeighting.objects.get(section=section, subject=subject, academic_year=section.academic_year)
    except SubjectWeighting.DoesNotExist:
        return details

    for comp in weighting.components.all():
        scores = StudentScore.objects.filter(
            student=student,
            assessment__subject=subject,
            assessment__section=section,
            assessment__assessment_type=comp.assessment_type
        ).select_related('assessment')

        total_pct = Decimal('0')
        count = 0
        for s in scores:
            if s.assessment.total_marks > 0:
                total_pct += (s.marks_obtained / s.assessment.total_marks) * 100
                count += 1
        avg = round(total_pct / count, 1) if count > 0 else Decimal('0')
        weighted = round(avg * comp.weight_percentage / Decimal('100'), 1)
        details.append({
            'type': comp.assessment_type.name,
            'weight': comp.weight_percentage,
            'avg_pct': avg,
            'weighted_score': weighted,
        })
    return details


def _get_letter_grade(score, grade_settings):
    """Return letter grade, remark, and grade point for a given score."""
    for g in grade_settings:
        if g.min_score <= score <= g.max_score:
            return {'letter': g.letter, 'remark': g.remark, 'grade_point': g.grade_point}
    return {'letter': '-', 'remark': '', 'grade_point': Decimal('0')}
