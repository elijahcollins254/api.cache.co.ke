from django.urls import path

from .views import StudyJournalView, StudyWorkspaceView

urlpatterns = [
    path('journal/', StudyJournalView.as_view(), name='study-journal'),
    path('workspace/', StudyWorkspaceView.as_view(), name='study-workspace'),
]
