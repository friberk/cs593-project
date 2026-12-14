package VeterinarianCare {
    private import ScalarValues::*;

    item def VetXmlRequest;
    item def VetListResult {
        attribute vetCount : ScalarValues::Integer;
    }
    item def VetPageQuery {
        attribute pageIndex : ScalarValues::Integer;
    }
    item def VetPageResult {
        attribute vetCount : ScalarValues::Integer;
    }
    port def VetWebPort {
        doc /* Receives the XML veterinarian listing requests and returns their results. */
        in item xmlRequest : VetXmlRequest;
        out item xmlResponse : VetListResult;
    }
    port def VetQueryPort {
        doc /* Accepts repository queries for all veterinarians or one page and returns the result. */
        in item allVetsQuery : VetXmlRequest;
        out item allVetsResult : VetListResult;
        in item pageQuery : VetPageQuery;
        out item pageResult : VetPageResult;
    }

    part def VeterinarianCare {
        doc /* Maintains veterinarian records and serves veterinarian listings. */
        port webRequests : VetWebPort;
        part veterinarians : Vet [0..*];
        part specialties : Specialty [0..*];
        part vetController : VetController;
        part vetRepository : VetRepository;
        bind vetController.webRequests = webRequests;
        connection controllerQueries connect vetController.queries to vetRepository.queries;
    }

    part def Specialty {
        doc /* A veterinarian's named area of clinical expertise. */
    }

    part def Vet {
        doc /* A veterinarian and its specialties. */
        part specialties : Specialty [0..*];
    }

    part def VetController {
        doc /* Builds an XML-friendly list of veterinarians from repository results. */
        port webRequests : VetWebPort;
        port queries : ~VetQueryPort;
        part vetRepository : VetRepository;
        part veterinarians : Vet [0..*];
        perform action showXmlVetList : ShowXmlVetList {
            in port webRequests = VetController::webRequests;
            in port queries = VetController::queries;
        }
    }

    action def ShowXmlVetList {
        doc /* Way in: an XML veterinarian-list request arriving at VetController. */
        in port webRequests : VetWebPort;
        in port queries : ~VetQueryPort;
        action takeRequest accept request : VetXmlRequest via webRequests;
        action askForAll send request via queries;
        action takeResults accept results : VetListResult via queries;
        action answer send results via webRequests;
        first start then takeRequest;
        first takeRequest then askForAll;
        first askForAll then takeResults;
        first takeResults then answer;
        first answer then takeRequest;
    }

    part def VetRepository {
        doc /* Read-only queries that retrieve veterinarians, as a collection or a page. */
        port queries : VetQueryPort;
        part veterinarians : Vet [0..*];
        perform action findAllVets : FindAllVets {
            in port queries = VetRepository::queries;
        }
        perform action findVetsPage : FindVetsPage {
            in port queries = VetRepository::queries;
        }
    }

    action def FindAllVets {
        doc /* Way in: a request to VetRepository.findAll() for all veterinarian records. */
        in port queries : VetQueryPort;
        action takeQuery accept query : VetXmlRequest via queries;
        action returnVets send new VetListResult via queries;
        first start then takeQuery;
        first takeQuery then returnVets;
        first returnVets then takeQuery;
    }

    action def FindVetsPage {
        doc /* Way in: a paged request to VetRepository.findAll(Pageable). */
        in port queries : VetQueryPort;
        action takeQuery accept query : VetPageQuery via queries;
        action returnPage send new VetPageResult via queries;
        first start then takeQuery;
        first takeQuery then returnPage;
        first returnPage then takeQuery;
    }
}
