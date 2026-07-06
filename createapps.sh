#!/bin/bash

# List of apps to create
apps=(
    "case"
    "user"
    "product"
    "supply"
    "formulation"
    "comms"
    "utils"
    "materials"
)

# Create each app
for app in "${apps[@]}"; do
    python manage.py startapp $app
done
