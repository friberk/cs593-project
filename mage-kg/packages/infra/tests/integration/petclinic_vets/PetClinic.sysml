package PetClinic {
    part def PetClinic {
        doc /* A web-based veterinary clinic application. */
        part veterinarianCare : VeterinarianCare::VeterinarianCare;
        port veterinarianRequests : VeterinarianCare::VetWebPort;
        bind veterinarianCare.webRequests = veterinarianRequests;
    }
}
