from django.urls import path
from . import views

urlpatterns = [
    path('', views.home_view, name='home'),
    path('dashboard/', views.dashboard_router, name='dashboard_router'),

    # Dashboards
    path('admin_dashboard/', views.admin_dashboard, name='admin_dashboard'),
    path('teacher_dashboard/', views.teacher_dashboard, name='teacher_dashboard'),
    path('student_dashboard/', views.student_dashboard, name='student_dashboard'),
    path('parent_dashboard/', views.parent_dashboard, name='parent_dashboard'),

    # Admin features
    path('manage_users/', views.manage_users, name='manage_users'),
    path('timetable_gen/', views.timetable_gen, name='timetable_gen'),
    path('view_timetable/', views.view_timetable, name='view_timetable'),
    path('download_timetable_pdf/<int:section_id>/', views.download_timetable_pdf, name='download_timetable_pdf'),
    path('download_teacher_timetable_pdf/', views.download_teacher_timetable_pdf, name='download_teacher_timetable_pdf'),
    path('report_settings/', views.report_settings, name='report_settings'),
    path('manage_finance/', views.manage_finance, name='manage_finance'),
    path('manage_classes/', views.manage_classes, name='manage_classes'),
    path('student_profiles/', views.student_profiles, name='student_profiles'),
    path('student_profile/<int:student_id>/', views.student_profile_detail, name='student_profile_detail'),

    # Teacher features
    path('mark_attendance/', views.mark_attendance, name='mark_attendance'),
    path('manage_assessments/', views.manage_assessments, name='manage_assessments'),
    path('enter_marks/<int:assessment_id>/', views.enter_marks, name='enter_marks'),

    # Student features
    path('my_timetable/', views.my_timetable, name='my_timetable'),
    path('my_attendance/', views.my_attendance, name='my_attendance'),
    path('student_report/', views.student_report, name='student_report'),
    path('student_report/<int:student_id>/', views.student_report, name='student_report_detail'),
    path('view_reports/', views.view_reports, name='view_reports'),
    path('grade_settings/', views.grade_settings_view, name='grade_settings'),
    path('subject_comments/', views.subject_comments_view, name='subject_comments'),
]
