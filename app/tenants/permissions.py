"""School roles and the permissions each starts with.

New schemas are seeded with these through the tenant migrations; changing a
role's permissions for existing schools needs a new tenant migration.
"""

SCHOOL_ADMIN = "school_admin"
PRINCIPAL = "principal"
DEPUTY = "deputy"
TEACHER = "teacher"
CLASS_TEACHER = "class_teacher"
BURSAR = "bursar"
PARENT = "parent"

ROLES: dict[str, str] = {
    SCHOOL_ADMIN: "School admin",
    PRINCIPAL: "Principal / Head",
    DEPUTY: "Deputy (academics) / DoS",
    TEACHER: "Teacher",
    CLASS_TEACHER: "Class teacher",
    BURSAR: "Bursar",
    PARENT: "Parent / guardian",
}

ROLE_PERMISSIONS: dict[str, tuple[str, ...]] = {
    SCHOOL_ADMIN: (
        "school:manage", "users:manage", "structure:manage", "learners:read", "learners:write",
        "staff:read", "staff:write", "allocations:manage", "consent:manage", "sms:send", "sms:wallet",
    ),
    PRINCIPAL: (
        "learners:read", "staff:read", "exams:read", "results:publish", "report_cards:read",
        "analysis:read", "sms:send",
    ),
    DEPUTY: (
        "learners:read", "staff:read", "allocations:manage", "exams:read", "exams:manage", "grading:manage", "marks:read",
        "marks:unlock", "report_cards:read", "report_cards:generate", "analysis:read",
    ),
    TEACHER: ("learners:read", "exams:read", "marks:read", "marks:write"),
    CLASS_TEACHER: ("learners:read", "exams:read", "marks:read", "remarks:write", "attendance:write", "report_cards:read"),
    BURSAR: ("learners:read", "fees:read", "fees:manage", "payments:manage", "sms:send"),
    PARENT: ("own_learners:read", "consent:give"),
}
