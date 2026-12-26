def make_boolean_status_actions(field_name, object_name):
    def make_action(value, verb):
        def action(modeladmin, request, queryset):
            queryset.update(**{field_name: value})

        action.__name__ = f"{verb.lower()}_selected_{object_name.replace(' ', '_')}"
        action.description = f"{verb} selected {object_name}"
        return action

    return make_action(True, "Activate"), make_action(False, "Deactivate")
